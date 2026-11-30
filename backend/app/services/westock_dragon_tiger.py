"""WeStock 龙虎榜研究扩展。

这是独立研究数据，不属于 TSP 核心 Provider datasets。服务层负责：
- 将 jg/yyb/gslmr/gslxw 四类原始 JSON 标准化；
- 使用本地日 K 分区解析交易日，并在当期未就绪时回退上一交易日；
- 拒绝未来日期或与显式请求日期不一致的上游响应；
- 仅缓存已经结束的历史交易日。
"""

from __future__ import annotations

import contextlib
import json
import logging
from datetime import date as date_cls
from pathlib import Path
from typing import Any

from app.market_time import cn_today
from app.plugins.westock.client import to_tsp_symbol
from app.services import dragon_tiger

logger = logging.getLogger(__name__)

_TABS = ("jg", "yyb", "gslmr", "gslxw")


class WeStockResearchError(RuntimeError):
    """WeStock 龙虎榜响应不满足本地研究契约。"""


def _number(value: Any) -> float | None:
    if value in (None, "", "--"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _integer(value: Any) -> int | None:
    number = _number(value)
    return int(number) if number is not None else None


def _percent_to_ratio(value: Any) -> float | None:
    number = _number(value)
    return number / 100 if number is not None else None


def _symbol(value: Any) -> str | None:
    return to_tsp_symbol(str(value or ""))


def _provider():
    from app.data_providers import custom as custom_sources

    try:
        if not custom_sources.is_custom_provider("westock"):
            return None
        return custom_sources.get_provider("westock")
    except Exception as exc:  # noqa: BLE001 - 插件未安装/不可用统一降级
        logger.warning("WeStock Provider 不可用: %s", exc)
        return None


def _normalize_institutional(rows: object) -> list[dict[str, Any]]:
    """jg 数组位置来自旧版 JavaScript Skill 的原始 JSON。"""
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, list) or len(row) < 10:
            continue
        symbol = _symbol(row[0])
        if symbol is None:
            continue
        out.append(
            {
                "symbol": symbol,
                "source_code": str(row[0]),
                "name": str(row[1] or ""),
                "range_days": _integer(row[2]),
                "institution_buy_seats": _integer(row[3]),
                "institution_buy_amount": _number(row[4]),
                "change_pct": _percent_to_ratio(row[5]),
                "buy_amount": _number(row[6]),
                "net_amount": _number(row[7]),
                "net_rate": _percent_to_ratio(row[8]),
                "rank": _integer(row[9]),
            }
        )
    return out


def _paired_stocks(codes: Any, names: Any) -> list[dict[str, str]]:
    code_list = str(codes or "").split(";") if codes else []
    name_list = str(names or "").split(";") if names else []
    out: list[dict[str, str]] = []
    for index, code in enumerate(code_list):
        symbol = _symbol(code)
        if symbol is None:
            continue
        name = name_list[index] if index < len(name_list) else ""
        out.append({"symbol": symbol, "source_code": code, "name": name})
    return out


def _normalize_active_seats(rows: object) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, list) or len(row) < 5:
            continue
        out.append(
            {
                "id": str(row[0] or ""),
                "name": str(row[1] or ""),
                "stocks": _paired_stocks(row[2], row[3]),
                "net_amount": _number(row[4]),
            }
        )
    return out


def _normalize_branches(rows: object) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    return [
        {
            "id": str(row.get("id") or ""),
            "name": str(row.get("name") or ""),
            "win_rate": _number(row.get("winRate")),
            "net_amount": _number(row.get("netAmt")),
        }
        for row in rows
        if isinstance(row, dict)
    ]


def _normalize_high_win_buys(rows: object) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = _symbol(row.get("code"))
        if symbol is None:
            continue
        out.append(
            {
                "symbol": symbol,
                "source_code": str(row.get("code") or ""),
                "name": str(row.get("name") or ""),
                "range_days": _integer(row.get("tdDays")),
                "net_amount": _number(row.get("netAmt")),
                "change_pct": _percent_to_ratio(row.get("upRate")),
                "buy_amount": _number(row.get("bAmt")),
                "sell_amount": _number(row.get("sAmt")),
                # 上游字段名为 exc，保留百分数原值，避免未经文档验证的二次解释。
                "excess_return_pct": _number(row.get("exc")),
                "win_count": _integer(row.get("winNum")),
                "branches": _normalize_branches(row.get("branchList")),
            }
        )
    return out


def _normalize_stock_list(rows: object) -> list[dict[str, str]]:
    if not isinstance(rows, list):
        return []
    out: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = _symbol(row.get("code"))
        if symbol is None:
            continue
        out.append(
            {
                "symbol": symbol,
                "source_code": str(row.get("code") or ""),
                "name": str(row.get("name") or ""),
            }
        )
    return out


def _normalize_high_win_seats(rows: object) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    return [
        {
            "id": str(row.get("id") or ""),
            "name": str(row.get("name") or ""),
            "net_amount": _number(row.get("netAmt")),
            "win_rate": _number(row.get("winRate")),
            "stocks": _normalize_stock_list(row.get("stockList")),
        }
        for row in rows
        if isinstance(row, dict)
    ]


def normalize_payload(raw: dict[str, Any], expected: date_cls | None = None) -> dict[str, Any]:
    """校验日期并将四类榜单映射为稳定的研究契约。"""
    try:
        actual = date_cls.fromisoformat(str(raw.get("date") or ""))
    except ValueError as exc:
        raise WeStockResearchError("上游响应缺少有效 date") from exc
    today = cn_today()
    if actual > today:
        raise WeStockResearchError(f"上游返回未来日期 {actual.isoformat()}，已拒绝")
    if expected is not None and actual != expected:
        raise WeStockResearchError(
            f"上游日期 {actual.isoformat()} 与请求日期 {expected.isoformat()} 不一致"
        )

    institutional = _normalize_institutional(raw.get("jg"))
    active_seats = _normalize_active_seats(raw.get("yyb"))
    high_win_buys = _normalize_high_win_buys(raw.get("gslmr"))
    high_win_seats = _normalize_high_win_seats(raw.get("gslxw"))
    return {
        "state": "ok",
        "trade_date": actual.isoformat(),
        "institutional": institutional,
        "active_seats": active_seats,
        "high_win_buys": high_win_buys,
        "high_win_seats": high_win_seats,
        "counts": {
            "institutional": len(institutional),
            "active_seats": len(active_seats),
            "high_win_buys": len(high_win_buys),
            "high_win_seats": len(high_win_seats),
        },
    }


def _cache_path(data_dir: Path, day: date_cls) -> Path:
    return data_dir / "westock_dragon_tiger" / f"date={day.isoformat()}.json"


def _load_cache(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) and payload.get("state") == "ok" else None


def _store_cache(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _fetch(provider: Any, expected: date_cls | None) -> dict[str, Any]:
    raw = provider.dragon_tiger_research(expected.isoformat() if expected else None)
    if not isinstance(raw, dict) or not any(tab in raw for tab in _TABS):
        raise WeStockResearchError("上游未返回四类龙虎榜数据")
    return normalize_payload(raw, expected)


def get_westock_dragon_tiger(data_dir: Path, target: date_cls | None = None) -> dict[str, Any]:
    """获取四类 WeStock 龙虎榜研究数据。"""
    today = cn_today()
    if target is not None and target > today:
        return {
            "state": "no_data",
            "requested_date": target.isoformat(),
            "message": "请求日期晚于北京时间当前日期，已拒绝",
        }

    if target is None:
        days = dragon_tiger._local_trading_days(data_dir)
        target = max(days) if days else None
    trade_date = dragon_tiger.resolve_trade_date(data_dir, target)
    requested = trade_date.isoformat() if trade_date else None

    if trade_date is not None and trade_date < today:
        cached = _load_cache(_cache_path(data_dir, trade_date))
        if cached is not None:
            return cached

    provider = _provider()
    if provider is None:
        return {"state": "source_unavailable", "requested_date": requested}

    try:
        payload = _fetch(provider, trade_date)
        payload["requested_date"] = requested
        actual = date_cls.fromisoformat(payload["trade_date"])
        if actual < today:
            with contextlib.suppress(OSError):
                _store_cache(_cache_path(data_dir, actual), payload)
        return payload
    except WeStockResearchError as exc:
        if trade_date is not None:
            previous = dragon_tiger._prev_trading_day(data_dir, trade_date)
            if previous is not None:
                cached = _load_cache(_cache_path(data_dir, previous))
                if cached is not None:
                    return {**cached, "state": "fallback_prev", "requested_date": requested}
                try:
                    previous_payload = _fetch(provider, previous)
                    previous_payload["requested_date"] = previous.isoformat()
                    if previous < today:
                        with contextlib.suppress(OSError):
                            _store_cache(_cache_path(data_dir, previous), previous_payload)
                    return {
                        **previous_payload,
                        "state": "fallback_prev",
                        "requested_date": requested,
                    }
                except WeStockResearchError:
                    pass
        logger.warning("WeStock 龙虎榜拉取失败: %s", exc)
        return {"state": "no_data", "requested_date": requested, "message": str(exc)}
