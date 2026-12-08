"""看板历史日期: 非交易日归一到最近本地交易日, 不访问实时行情。

背景: enriched 按交易日落盘分区 (data/kline_daily_enriched/date=*), 而 DatePicker
是通用日历, 周末/节假日也能选。精确匹配会让所有卡片变空, 看起来像"没落盘"。
"""
from __future__ import annotations

import types
from datetime import date

from app.services.market_overview_builder import _resolve_trading_date


def _repo(row, *, raises: bool = False):
    calls = []

    def execute_one(sql, params=None):
        calls.append((sql, params))
        if raises:
            raise RuntimeError("view unavailable")
        return row

    return types.SimpleNamespace(execute_one=execute_one, calls=calls)


def test_sunday_resolves_to_previous_trading_day():
    repo = _repo((date(2026, 12, 4),))
    assert _resolve_trading_date(repo, date(2026, 12, 6)) == date(2026, 12, 4)
    sql, params = repo.calls[0]
    assert "max(date)" in sql and "kline_enriched" in sql
    assert params == [date(2026, 12, 6)]


def test_trading_day_resolves_to_itself():
    repo = _repo((date(2026, 12, 4),))
    assert _resolve_trading_date(repo, date(2026, 12, 4)) == date(2026, 12, 4)


def test_string_date_from_duckdb_is_parsed():
    repo = _repo(("2026-12-04",))
    assert _resolve_trading_date(repo, date(2026, 12, 6)) == date(2026, 12, 4)


def test_out_of_range_returns_none_to_keep_previous_behavior():
    assert _resolve_trading_date(_repo((None,)), date(2025, 1, 1)) is None
    assert _resolve_trading_date(_repo(None), date(2025, 1, 1)) is None


def test_view_failure_is_non_fatal():
    assert _resolve_trading_date(_repo(None, raises=True), date(2026, 12, 6)) is None
