"""WeStock financial Provider backed by the installed JavaScript Skill.

Only ``financial`` is declared. Daily/minute/realtime remain routed to TickFlow or other native
providers. Research-only commands such as 龙虎榜 are exposed by the client but are not misdeclared
as a core Provider dataset.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import polars as pl

from app.market_time import cn_today
from app.plugins.westock.client import WeStockError, WeStockJSClient, availability, to_tsp_symbol

logger = logging.getLogger(__name__)

_DATASETS = ("financial",)
_HISTORY_PERIODS = 8
_STATEMENT_TYPES = {
    "income": "lrb",
    "balance_sheet": "zcfz",
    "cash_flow": "xjll",
    "metrics": "lrb",
}

_INCOME_FIELD_MAP = {
    "TotalOperatingRevenue": "revenue",
    "OperatingCost": "operating_cost",
    "OperatingExpense": "selling_expense",
    "TotalAdminExpense": "admin_expense",
    "FinancialExpense": "financial_expense",
    "RAndD": "rd_expense",
    "OperatingProfit": "operating_profit",
    "TotalProfit": "total_profit",
    "NPParentCompanyOwners": "net_income_attributable",
    "BasicEPS": "basic_eps",
    "DilutedEPS": "diluted_eps",
}
_BALANCE_FIELD_MAP = {
    "TotalAssets": "total_assets",
    "TotalCurrentAssets": "total_current_assets",
    "TotalNonCurrentAssets": "total_non_current_assets",
    "CashEquivalents": "cash_and_equivalents",
    "Inventories": "inventory",
    "TotalLiability": "total_liabilities",
    "TotalCurrentLiability": "total_current_liabilities",
    "TotalNonCurrentLiability": "total_non_current_liabilities",
    "TotalShareholderEquity": "total_equity",
    "ContractLiability": "contract_liabilities",
    "InterestBearDebt": "interest_bearing_debt",
    "PaidInCapital": "paid_in_capital",
}
_CASHFLOW_FIELD_MAP = {
    "NetOperateCashFlow": "net_operating_cash_flow",
    "NetInvestCashFlow": "net_investing_cash_flow",
    "NetFinanceCashFlow": "net_financing_cash_flow",
    "FCFF": "free_cash_flow_firm",
    "FCFE": "free_cash_flow_equity",
}
_METRICS_FIELD_MAP = {
    "BasicEPS": "eps_basic",
    "DilutedEPS": "eps_diluted",
}
_METADATA_FIELDS = {"EndDate", "InfoPublDate", "SecuCode", "EnterpriseType"}


@dataclass
class _WeStockConfig:
    name: str = "westock"
    display_name: str = "WeStock"
    datasets: dict = field(default_factory=lambda: dict.fromkeys(_DATASETS))
    path: None = None
    builtin: bool = True


def _to_float(value: Any) -> float | None:
    if value in (None, "", "--"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _iso_date(value: Any) -> str | None:
    text = str(value or "").strip()
    if len(text) < 10:
        return None
    candidate = text[:10]
    try:
        return date.fromisoformat(candidate).isoformat()
    except ValueError:
        return None


def _snake_case(name: str) -> str:
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    return text.replace("__", "_").lower()


class WeStockProvider:
    name = "westock"
    builtin = True

    def __init__(self, client: WeStockJSClient | None = None) -> None:
        self.config = _WeStockConfig()
        self._client = client or WeStockJSClient()

    def close(self) -> None:
        return None

    def get_financials(
        self,
        table: str,
        symbols: list[str],
        latest_only: bool = True,
    ) -> pl.DataFrame:
        """Return canonical financial rows with announcement dates.

        Rows without a valid symbol/report period are dropped. Rows announced after the current
        China-market date are also dropped so upstream clock drift cannot leak future information
        into backtests.
        """
        if table == "shares" or not symbols:
            return pl.DataFrame()
        statement = _STATEMENT_TYPES.get(table)
        if statement is None:
            return pl.DataFrame()
        limit = 1 if latest_only else _HISTORY_PERIODS
        try:
            records = self._client.finance(statement, symbols, limit=limit)
        except (WeStockError, ValueError) as exc:
            logger.warning("WeStock 财务 %s 拉取失败: %s", table, exc)
            return pl.DataFrame()

        field_map = {
            "income": _INCOME_FIELD_MAP,
            "balance_sheet": _BALANCE_FIELD_MAP,
            "cash_flow": _CASHFLOW_FIELD_MAP,
            "metrics": _METRICS_FIELD_MAP,
        }[table]
        today = cn_today()
        rows: list[dict[str, Any]] = []
        for record in records:
            symbol = to_tsp_symbol(str(record.get("SecuCode") or ""))
            period_end = _iso_date(record.get("EndDate"))
            announce_date = _iso_date(record.get("InfoPublDate"))
            if symbol is None or period_end is None:
                continue
            if date.fromisoformat(period_end) > today:
                logger.warning("WeStock 丢弃未来报告期: %s %s", symbol, period_end)
                continue
            if announce_date is not None and date.fromisoformat(announce_date) > today:
                logger.warning("WeStock 丢弃未来公告: %s %s", symbol, announce_date)
                continue

            row: dict[str, Any] = {
                "symbol": symbol,
                "period_end": period_end,
                "announce_date": announce_date,
            }
            for source, target in field_map.items():
                row[target] = _to_float(record.get(source))
            # Preserve source-specific numeric fields as snake_case extension columns.
            for source, value in record.items():
                if source in _METADATA_FIELDS or source in field_map:
                    continue
                number = _to_float(value)
                if number is not None:
                    row.setdefault(_snake_case(source), number)
            rows.append(row)

        if not rows:
            return pl.DataFrame()
        return (
            pl.DataFrame(rows, infer_schema_length=None)
            .unique(subset=["symbol", "period_end"], keep="last")
            .sort(["symbol", "period_end"])
        )

    def dragon_tiger_research(self, date: str | None = None) -> dict[str, Any]:
        """Research-only raw JSON for jg/yyb/gslmr/gslxw; not a routed dataset."""
        tabs = ["jg", "yyb", "gslmr", "gslxw"]
        try:
            return self._client.lhb_tabs(tabs, date)
        except WeStockError as exc:
            logger.warning("WeStock 龙虎榜拉取失败: %s", exc)
            return {}

    def dragon_tiger_raw(self, tab: str, date: str | None = None) -> dict[str, Any]:
        """Compatibility helper for one WeStock 龙虎榜 tab."""
        try:
            return self._client.lhb(tab, date)
        except WeStockError as exc:
            logger.warning("WeStock 龙虎榜 %s 拉取失败: %s", tab, exc)
            return {}

    def test_dataset(self, dataset: str, symbols: list[str] | None = None) -> dict[str, Any]:
        if dataset != "financial":
            return {
                "provider": self.name,
                "dataset": dataset,
                "rows": 0,
                "columns": [],
                "preview": [],
                "error": "WeStock 仅声明 financial；行情继续使用 TickFlow",
            }
        sample = symbols or ["600519.SH"]
        frame = self.get_financials("income", sample, latest_only=True)
        return {
            "provider": self.name,
            "dataset": dataset,
            "rows": frame.height,
            "columns": frame.columns,
            "preview": frame.head(3).to_dicts(),
            **({"error": "未取得财务数据"} if frame.is_empty() else {}),
        }


__all__ = ["WeStockProvider", "availability"]
