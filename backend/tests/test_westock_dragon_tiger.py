"""WeStock 龙虎榜研究服务测试（离线）。"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from app.services import westock_dragon_tiger as wdt


def _raw(day: str = "2026-11-28") -> dict:
    return {
        "date": day,
        "jg": [
            [
                "sz002261",
                "拓维信息",
                "3",
                2,
                197328025.99,
                10.0173,
                266666898.36,
                69338872.37,
                1,
                1,
                {"hotMoney": []},
            ]
        ],
        "yyb": [
            ["sgt", "深股通专用", "sz300339;sh600519", "润和软件;贵州茅台", 318803463.24],
            ["empty", "无关联股票席位", "", "", -608400.0],
        ],
        "gslmr": [
            {
                "code": "sh113678",
                "name": "中贝转债",
                "tdDays": "3",
                "netAmt": 556760730,
                "upRate": 12.1602,
                "bAmt": 556760730,
                "sAmt": 0,
                "exc": 1097.48,
                "winNum": 2,
                "branchList": [
                    {
                        "id": "seat-1",
                        "name": "测试席位",
                        "winRate": 0.5014,
                        "netAmt": 397302520,
                    }
                ],
            }
        ],
        "gslxw": [
            {
                "id": "seat-2",
                "name": "高胜率席位",
                "netAmt": 235200,
                "winRate": 0.5714,
                "stockList": [{"code": "sh900925", "name": "机电B股"}],
            }
        ],
    }


class _FakeProvider:
    def __init__(self, by_date: dict[str | None, dict] | None = None):
        self.by_date = by_date or {}
        self.calls: list[str | None] = []

    def dragon_tiger_research(self, day: str | None = None) -> dict:
        self.calls.append(day)
        return self.by_date.get(day, {})


def _mk_days(data_dir: Path, *days: str) -> None:
    for day in days:
        (data_dir / "kline_daily" / f"date={day}").mkdir(parents=True, exist_ok=True)


def test_normalize_four_tabs_and_units(monkeypatch):
    monkeypatch.setattr(wdt, "cn_today", lambda: date(2026, 11, 30))
    payload = wdt.normalize_payload(_raw(), date(2026, 11, 28))

    institution = payload["institutional"][0]
    assert institution["symbol"] == "002261.SZ"
    assert institution["range_days"] == 3
    assert institution["institution_buy_amount"] == pytest.approx(197328025.99)
    assert institution["change_pct"] == pytest.approx(0.100173)
    assert institution["net_rate"] == pytest.approx(0.01)

    seat = payload["active_seats"][0]
    assert [stock["symbol"] for stock in seat["stocks"]] == ["300339.SZ", "600519.SH"]
    assert payload["active_seats"][1]["stocks"] == []

    high_win = payload["high_win_buys"][0]
    assert high_win["symbol"] == "113678.SH"
    assert high_win["change_pct"] == pytest.approx(0.121602)
    assert high_win["excess_return_pct"] == pytest.approx(1097.48)
    assert high_win["branches"][0]["win_rate"] == pytest.approx(0.5014)

    high_win_seat = payload["high_win_seats"][0]
    assert high_win_seat["win_rate"] == pytest.approx(0.5714)
    assert high_win_seat["stocks"][0]["symbol"] == "900925.SH"
    assert payload["counts"] == {
        "institutional": 1,
        "active_seats": 2,
        "high_win_buys": 1,
        "high_win_seats": 1,
    }


def test_future_and_mismatched_response_dates_are_rejected(monkeypatch):
    monkeypatch.setattr(wdt, "cn_today", lambda: date(2026, 11, 30))
    with pytest.raises(wdt.WeStockResearchError, match="未来日期"):
        wdt.normalize_payload(_raw("2026-12-01"))
    with pytest.raises(wdt.WeStockResearchError, match="不一致"):
        wdt.normalize_payload(_raw("2026-11-28"), date(2026, 11, 27))


def test_source_unavailable_and_future_request(tmp_path, monkeypatch):
    monkeypatch.setattr(wdt, "cn_today", lambda: date(2026, 11, 30))
    monkeypatch.setattr(wdt, "_provider", lambda: None)
    _mk_days(tmp_path, "2026-11-28")

    assert wdt.get_westock_dragon_tiger(tmp_path)["state"] == "source_unavailable"
    future = wdt.get_westock_dragon_tiger(tmp_path, date(2026, 12, 1))
    assert future["state"] == "no_data"
    assert "晚于" in future["message"]


def test_historical_fetch_is_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(wdt, "cn_today", lambda: date(2026, 11, 30))
    _mk_days(tmp_path, "2026-11-28")
    provider = _FakeProvider({"2026-11-28": _raw()})
    monkeypatch.setattr(wdt, "_provider", lambda: provider)

    first = wdt.get_westock_dragon_tiger(tmp_path)
    assert first["state"] == "ok"
    assert first["trade_date"] == "2026-11-28"
    cache = tmp_path / "westock_dragon_tiger" / "date=2026-11-28.json"
    assert json.loads(cache.read_text(encoding="utf-8"))["state"] == "ok"

    provider.calls.clear()
    second = wdt.get_westock_dragon_tiger(tmp_path, date(2026, 11, 29))
    assert second["trade_date"] == "2026-11-28"
    assert provider.calls == []


def test_unready_target_falls_back_one_trading_day(tmp_path, monkeypatch):
    monkeypatch.setattr(wdt, "cn_today", lambda: date(2026, 11, 30))
    _mk_days(tmp_path, "2026-11-27", "2026-11-28", "2026-11-30")
    provider = _FakeProvider(
        {
            "2026-11-30": {},
            "2026-11-28": _raw("2026-11-28"),
        }
    )
    monkeypatch.setattr(wdt, "_provider", lambda: provider)

    payload = wdt.get_westock_dragon_tiger(tmp_path, date(2026, 11, 30))
    assert payload["state"] == "fallback_prev"
    assert payload["requested_date"] == "2026-11-30"
    assert payload["trade_date"] == "2026-11-28"
    assert provider.calls == ["2026-11-30", "2026-11-28"]


def test_wrong_upstream_date_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(wdt, "cn_today", lambda: date(2026, 11, 30))
    _mk_days(tmp_path, "2026-11-28")
    provider = _FakeProvider({"2026-11-28": _raw("2026-11-30")})
    monkeypatch.setattr(wdt, "_provider", lambda: provider)

    payload = wdt.get_westock_dragon_tiger(tmp_path, date(2026, 11, 28))
    assert payload["state"] == "no_data"
    assert "不一致" in payload["message"]
    assert not (tmp_path / "westock_dragon_tiger").exists()
