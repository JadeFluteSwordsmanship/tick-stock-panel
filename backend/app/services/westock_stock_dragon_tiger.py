"""WeStock 个股龙虎榜明细。

通过原生 WeStock CLI 的 JSON 输出获取指定股票、指定交易日的上榜原因及
买一至买五 / 卖一至卖五营业部席位。该研究数据不属于 TSP 核心 Provider datasets。
"""

from __future__ import annotations

import contextlib
import json
import logging
from datetime import date as date_cls
from pathlib import Path
from typing import Any

from app.market_time import cn_today
from app.plugins.westock.client import (
    WeStockCLIClient,
    WeStockError,
    cli_availability,
    to_tsp_symbol,
    to_westock_symbol,
)

logger = logging.getLogger(__name__)

_BUY_RANK = "买入营业部排行榜"
_SELL_RANK = "卖出营业部排行榜"


class WeStockStockResearchError(RuntimeError):
    """个股龙虎榜响应不满足本地研究契约。"""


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


def _nested_rows(value: Any, field: str) -> list[dict[str, Any]]:
    if isinstance(value, str):
        if not value.strip():
            return []
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise WeStockStockResearchError(f"{field} 不是有效 JSON") from exc
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise WeStockStockResearchError(f"{field} 结构不是对象数组")
    return value


def _iso_date(value: Any) -> date_cls:
    try:
        return date_cls.fromisoformat(str(value or ""))
    except ValueError as exc:
        raise WeStockStockResearchError("上游响应缺少有效 date") from exc


def _reason_bucket(groups: dict[str, dict[str, Any]], reason: str) -> dict[str, Any]:
    return groups.setdefault(
        reason,
        {
            "reason": reason,
            "total_buy": None,
            "total_sell": None,
            "net_buy": None,
            "buyers": [],
            "sellers": [],
        },
    )


def _seat(detail: dict[str, Any]) -> dict[str, Any] | None:
    rank = _integer(detail.get("Rank"))
    name = str(detail.get("Name") or "").strip()
    if rank is None or rank < 1 or rank > 5 or not name:
        return None
    buy = _number(detail.get("Buy"))
    sell = _number(detail.get("Sell"))
    net = buy - sell if buy is not None and sell is not None else None
    return {
        "rank": rank,
        "name": name,
        "buy_amount": buy,
        "sell_amount": sell,
        "net_amount": net,
        "hot_money_tags": str(detail.get("HotMoneyTags") or "").strip(),
    }


def normalize_stock_payload(
    raw: object,
    *,
    symbol: str,
    expected: date_cls,
) -> dict[str, Any]:
    """校验并标准化 WeStock CLI 的个股龙虎榜 JSON。"""
    if not isinstance(raw, list):
        raise WeStockStockResearchError("上游响应不是列表")
    if not raw:
        raise WeStockStockResearchError("该股票在请求日期无龙虎榜明细")

    expected_source = to_westock_symbol(symbol)
    expected_symbol = to_tsp_symbol(expected_source)
    if expected_symbol is None:
        raise WeStockStockResearchError(f"无法标准化股票代码 {symbol}")

    today = cn_today()
    if expected > today:
        raise WeStockStockResearchError("请求日期晚于北京时间当前日期，已拒绝")

    groups: dict[str, dict[str, Any]] = {}
    name = ""
    close_price: float | None = None
    seen_details: set[tuple[str, str, int, str]] = set()

    for item in raw:
        if not isinstance(item, dict):
            raise WeStockStockResearchError("上游响应包含非对象记录")
        actual = _iso_date(item.get("date"))
        if actual > today:
            raise WeStockStockResearchError(f"上游返回未来日期 {actual.isoformat()}，已拒绝")
        if actual != expected:
            raise WeStockStockResearchError(
                f"上游日期 {actual.isoformat()} 与请求日期 {expected.isoformat()} 不一致"
            )
        actual_source = str(item.get("code") or "").strip().lower()
        if actual_source != expected_source:
            raise WeStockStockResearchError(
                f"上游股票 {actual_source or 'unknown'} 与请求股票 {expected_source} 不一致"
            )

        if not name:
            name = str(item.get("name") or "").strip()
        if close_price is None:
            close_price = _number(item.get("closePrice"))

        infos = _nested_rows(item.get("LhbInfos"), "LhbInfos")
        if not infos and item.get("Reason"):
            infos = [item]
        for info in infos:
            reason = str(info.get("Reason") or item.get("Reason") or "未注明上榜原因").strip()
            bucket = _reason_bucket(groups, reason)
            bucket["total_buy"] = _number(info.get("TotalBuy"))
            bucket["total_sell"] = _number(info.get("TotalSell"))
            bucket["net_buy"] = _number(info.get("NetBuy"))

        details = _nested_rows(item.get("LhbTradingDetails"), "LhbTradingDetails")
        for detail in details:
            reason = str(detail.get("Reason") or item.get("Reason") or "未注明上榜原因").strip()
            rank_type = str(detail.get("RankType") or "").strip()
            target_key = "buyers" if rank_type == _BUY_RANK else "sellers" if rank_type == _SELL_RANK else None
            if target_key is None:
                continue
            seat = _seat(detail)
            if seat is None:
                continue
            detail_key = (reason, target_key, seat["rank"], seat["name"])
            if detail_key in seen_details:
                continue
            seen_details.add(detail_key)
            _reason_bucket(groups, reason)[target_key].append(seat)

    reasons = list(groups.values())
    for group in reasons:
        group["buyers"].sort(key=lambda row: row["rank"])
        group["sellers"].sort(key=lambda row: row["rank"])
    if not reasons:
        raise WeStockStockResearchError("该股票在请求日期无可用龙虎榜明细")

    return {
        "state": "ok",
        "symbol": expected_symbol,
        "source_code": expected_source,
        "name": name,
        "trade_date": expected.isoformat(),
        "close_price": close_price,
        "reasons": reasons,
        "reason_count": len(reasons),
    }


def _cache_path(data_dir: Path, symbol: str, day: date_cls) -> Path:
    return (
        data_dir
        / "westock_stock_dragon_tiger"
        / f"date={day.isoformat()}"
        / f"symbol={symbol}.json"
    )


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


def get_westock_stock_dragon_tiger(
    data_dir: Path,
    symbol: str,
    target: date_cls,
) -> dict[str, Any]:
    """获取指定股票、指定交易日的 WeStock 龙虎榜营业部明细。"""
    today = cn_today()
    requested = target.isoformat()
    try:
        normalized_symbol = to_tsp_symbol(to_westock_symbol(symbol))
    except ValueError as exc:
        return {
            "state": "no_data",
            "requested_date": requested,
            "symbol": symbol,
            "message": str(exc),
        }
    if normalized_symbol is None:
        return {
            "state": "no_data",
            "requested_date": requested,
            "symbol": symbol,
            "message": "无法标准化股票代码",
        }
    if target > today:
        return {
            "state": "no_data",
            "requested_date": requested,
            "symbol": normalized_symbol,
            "message": "请求日期晚于北京时间当前日期，已拒绝",
        }

    cache_path = _cache_path(data_dir, normalized_symbol, target)
    if target < today:
        cached = _load_cache(cache_path)
        if cached is not None:
            return cached

    available, reason = cli_availability()
    if not available:
        return {
            "state": "source_unavailable",
            "requested_date": requested,
            "symbol": normalized_symbol,
            "message": reason,
        }

    try:
        raw = WeStockCLIClient().stock_lhb(normalized_symbol, requested)
        payload = normalize_stock_payload(raw, symbol=normalized_symbol, expected=target)
        payload["requested_date"] = requested
        if target < today:
            with contextlib.suppress(OSError):
                _store_cache(cache_path, payload)
        return payload
    except (WeStockError, WeStockStockResearchError, ValueError) as exc:
        logger.warning("WeStock 个股龙虎榜拉取失败 %s %s: %s", normalized_symbol, requested, exc)
        return {
            "state": "no_data",
            "requested_date": requested,
            "symbol": normalized_symbol,
            "message": str(exc),
        }
