"""ETF 溢折率历史落盘 — 供 ETF 轮动策略做「同类 ETF 里溢价最低」选券。

数据口径
--------
* WeStock ``etf nav <codes> --start --end`` 一次返回全部标的的
  ``closePrice``（二级市场收盘价）与 ``nav``（单位净值）；
  溢价率 = ``(closePrice / nav - 1) * 100``，单位是百分数（14.82 表示 +14.82%）。
* 当日 NAV 尚未公布时 WeStock 会用 ``nav == closePrice`` 占位，伪装成 0 溢价。
  这种未完成 bar 一律剔除（fail-closed），再用 ``etf overview --date`` 的
  ``etfDisc`` 补上当日真实溢价；补不到就留空，策略侧按最近交易日回退。
* 所有日期必须 <= 北京今天；不写未来分区、不插值、不用盘中值冒充收盘值。

落盘位置沿用扩展时序表约定：
``data/ext_data/etf_premium/timeseries/date=YYYY-MM-DD/part.parquet``。
策略通过白名单模块 ``app.strategy.market_data.get_ext_timeseries("etf_premium")``
只读访问，不允许策略源码直接调用 WeStock CLI 或任意文件读写。
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from app.market_time import cn_today
from app.plugins.westock.client import WeStockCLIClient, to_tsp_symbol
from app.services.ext_data import ExtConfig, ExtConfigStore, ExtField, _invalidate_ext_derived
from app.services.fs_utils import atomic_write_parquet

logger = logging.getLogger(__name__)

CONFIG_ID = "etf_premium"
CONFIG_LABEL = "ETF 溢折率（纳指）"
DESCRIPTION = (
    "WeStock ETF 单位净值 / 收盘价推算的每日溢折率(%), 供 ETF 动量轮动策略选溢价最低标的; "
    "NAV 未公布日使用 etf overview 的 etfDisc 补齐。"
)

# 参与「溢价最低」比较的纳指 ETF；顺序即同溢价时的确定性兜底顺序。
NASDAQ_ETF_SYMBOLS: tuple[str, ...] = ("159660.SZ", "513870.SH", "159941.SZ")

DEFAULT_HISTORY_DAYS = 400
# NAV 未公布的日期一般只有当天 1 个；限制 overlay 调用次数，避免异常数据打爆 CLI。
MAX_OVERVIEW_DATES = 5
# nav == closePrice 的占位判定容差 (价格小数位到 1e-4, 用更严的阈值)。
PLACEHOLDER_EPS = 1e-9

_PARTITION_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "premium_pct": pl.Float64,
    "close_price": pl.Float64,
    "nav": pl.Float64,
    "premium_source": pl.Utf8,
}


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if out == out and out not in (float("inf"), float("-inf")) else None


def _parse_day(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def normalize_nav_rows(
    payload: Any,
    *,
    symbols: tuple[str, ...] = NASDAQ_ETF_SYMBOLS,
    start: date | None = None,
    end: date | None = None,
) -> tuple[list[dict[str, Any]], set[str]]:
    """纯函数: WeStock ``etf nav`` 原始数组 → 溢价行 + NAV 未公布日期集合。

    越界/未来/结构不合法/nav 占位/非有限数值的行一律丢弃, 不抛异常。
    """
    if not isinstance(payload, list):
        return [], set()
    allowed = set(symbols)
    today = cn_today()
    lo, hi = start or date(1990, 1, 1), min(end or today, today)
    rows: list[dict[str, Any]] = []
    unpublished: set[str] = set()
    for item in payload:
        if not isinstance(item, dict):
            continue
        symbol = to_tsp_symbol(str(item.get("code") or ""))
        if symbol is None or symbol not in allowed:
            continue
        day = _parse_day(item.get("date"))
        if day is None or not (lo <= day <= hi):
            continue
        close = _as_float(item.get("closePrice"))
        nav = _as_float(item.get("nav"))
        if close is None or nav is None or close <= 0 or nav <= 0:
            continue
        if abs(close - nav) < PLACEHOLDER_EPS:
            # 单位净值未公布: 收盘价被拿去占位, 溢价被伪造成 0。
            unpublished.add(day.isoformat())
            continue
        rows.append({
            "symbol": symbol,
            "date": day.isoformat(),
            "premium_pct": (close / nav - 1.0) * 100.0,
            "close_price": close,
            "nav": nav,
            "premium_source": "nav",
        })
    return rows, unpublished


def normalize_overview_rows(
    payload: Any,
    *,
    day: str,
    symbols: tuple[str, ...] = NASDAQ_ETF_SYMBOLS,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """纯函数: ``etf overview --date`` 的 ``etfDisc`` → 同结构溢价行。"""
    if not isinstance(payload, list):
        return []
    parsed = _parse_day(day)
    if parsed is None or parsed > (today or cn_today()):
        return []
    allowed = set(symbols)
    rows: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        symbol = to_tsp_symbol(str(item.get("code") or ""))
        if symbol is None or symbol not in allowed:
            continue
        row_day = _parse_day(item.get("date"))
        if row_day is None or row_day.isoformat() != day:
            continue
        premium = _as_float(item.get("etfDisc"))
        if premium is None:
            continue
        rows.append({
            "symbol": symbol,
            "date": day,
            "premium_pct": premium,
            "close_price": None,
            "nav": None,
            "premium_source": "overview",
        })
    return rows


def ensure_premium_config(data_dir: Path) -> None:
    """幂等注册扩展时序表配置, 让扩展数据页也能看到这张研究表。"""
    store = ExtConfigStore(data_dir)
    if store.get(CONFIG_ID) is not None:
        return
    config = ExtConfig(
        id=CONFIG_ID,
        label=CONFIG_LABEL,
        mode="timeseries",
        fields=[
            ExtField("premium_pct", "float", "溢折率(%)"),
            ExtField("close_price", "float", "收盘价"),
            ExtField("nav", "float", "单位净值"),
            ExtField("premium_source", "string", "来源"),
        ],
        description=DESCRIPTION,
    )
    try:
        store.create(config)
    except FileExistsError:
        # 同步并发/旧版本残留目录: 只要 config.json 最终存在即可。
        if store.get(CONFIG_ID) is None:
            store.upsert(config)


def premium_dir(data_dir: Path) -> Path:
    return data_dir / "ext_data" / CONFIG_ID / "timeseries"


def premium_status(data_dir: Path) -> dict[str, Any]:
    """落盘状态: 分区数、日期范围、行数。"""
    root = premium_dir(data_dir)
    days = sorted(
        entry.name.removeprefix("date=")
        for entry in root.glob("date=*")
        if entry.is_dir() and (entry / "part.parquet").exists()
    ) if root.is_dir() else []
    return {
        "config_id": CONFIG_ID,
        "root": str(root),
        "dates": len(days),
        "first_date": days[0] if days else None,
        "last_date": days[-1] if days else None,
    }


def sync_etf_premium(
    data_dir: Path,
    *,
    start: date | None = None,
    end: date | None = None,
    client: WeStockCLIClient | None = None,
    symbols: tuple[str, ...] = NASDAQ_ETF_SYMBOLS,
) -> dict[str, Any]:
    """回补一段日期的 ETF 溢折率并原子覆盖对应日分区。"""
    today = cn_today()
    hi = min(end or today, today)
    lo = start or (hi - timedelta(days=DEFAULT_HISTORY_DAYS))
    if lo > hi:
        raise ValueError("start 必须不晚于 end")
    cli = client or WeStockCLIClient()
    raw = cli.etf_nav(list(symbols), lo.isoformat(), hi.isoformat())
    rows, unpublished = normalize_nav_rows(raw, symbols=symbols, start=lo, end=hi)

    overlay_days = sorted(unpublished)[-MAX_OVERVIEW_DATES:]
    for day in overlay_days:
        try:
            overview = cli.etf_overview(list(symbols), day)
        except Exception as exc:  # noqa: BLE001 — 单日补数失败不回滚已取到的历史
            logger.warning("etf_premium: overview %s 失败, 跳过该日: %s", day, exc)
            continue
        rows.extend(normalize_overview_rows(overview, day=day, symbols=symbols, today=today))

    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_day[row["date"]].append(row)

    root = premium_dir(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    written = 0
    for day in sorted(by_day):
        day_rows = by_day[day]
        # 同一 (date, symbol) 只保留一条: overview 覆盖 nav 占位日, 稳定排序。
        dedup: dict[str, dict[str, Any]] = {}
        for row in sorted(day_rows, key=lambda item: (item["symbol"], item["premium_source"])):
            dedup[row["symbol"]] = row
        frame = pl.DataFrame(
            [
                {
                    "symbol": row["symbol"],
                    "premium_pct": row["premium_pct"],
                    "close_price": row["close_price"],
                    "nav": row["nav"],
                    "premium_source": row["premium_source"],
                }
                for row in dedup.values()
            ],
            schema=_PARTITION_SCHEMA,
        ).sort("symbol")
        dest = root / f"date={day}"
        dest.mkdir(parents=True, exist_ok=True)
        atomic_write_parquet(frame, dest / "part.parquet")
        written += frame.height

    ensure_premium_config(data_dir)
    _invalidate_ext_derived(data_dir)
    return {
        "rows_written": written,
        "dates_written": len(by_day),
        "start": lo.isoformat(),
        "end": hi.isoformat(),
        "nav_unpublished_dates": overlay_days,
        "nav_rows": sum(1 for row in rows if row["premium_source"] == "nav"),
        "overview_rows": sum(1 for row in rows if row["premium_source"] == "overview"),
        **premium_status(data_dir),
    }
