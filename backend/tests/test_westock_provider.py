"""WeStock JavaScript JSON bridge and financial Provider tests (offline)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml

from app.plugins.westock import client as wc
from app.plugins.westock import provider as wp
from app.plugins.westock.provider import WeStockProvider

_RAW_INCOME = {
    "BasicEPS": "65.66",
    "DilutedEPS": "65.66",
    "EndDate": "2025-12-31",
    "InfoPublDate": "2026-04-17 00:00:00 +0800 CST",
    "NPParentCompanyOwners": "82320067101.68",
    "OperatingCost": "14892277570.91",
    "OperatingExpense": "7253499600.68",
    "OperatingProfit": "114808950164.24",
    "RAndD": "190112246.58",
    "SecuCode": "sh600519",
    "TotalAdminExpense": "8320061659.66",
    "TotalOperatingRevenue": "172054171890.91",
    "TotalProfit": "114755261605.08",
}


class _FakeClient:
    def __init__(self, records=None):
        self.records = list(records or [])
        self.calls: list[tuple] = []

    def finance(self, statement, symbols, *, limit):
        self.calls.append((statement, symbols, limit))
        return [dict(row) for row in self.records]

    def lhb_tabs(self, tabs, date=None):
        return {"date": date, **{tab: [["sample"]] for tab in tabs}}

    def lhb(self, tab, date=None):
        return self.lhb_tabs([tab], date)


def test_finance_envelopes_are_parsed_without_markdown():
    one = {
        "code": 0,
        "data": {"stocks": [{"code": "sh600519", "data": {"EndDate": "2025-12-31"}}]},
    }
    series = {
        "code": 0,
        "data": {
            "code": "sz000001",
            "series": [
                {"date": "2025-09-30", "data": {"EndDate": "2025-09-30"}},
                {"date": "2025-12-31", "data": {"EndDate": "2025-12-31"}},
            ],
        },
    }

    rows = wc._extract_finance_rows([one, series])

    assert rows == [
        {"EndDate": "2025-12-31", "SecuCode": "sh600519"},
        {"EndDate": "2025-09-30", "SecuCode": "sz000001"},
        {"EndDate": "2025-12-31", "SecuCode": "sz000001"},
    ]


def test_symbol_conversion_is_strict():
    assert wc.to_westock_symbol("600519.SH") == "sh600519"
    assert wc.to_westock_symbol("000001.SZ") == "sz000001"
    assert wc.to_tsp_symbol("bj920001") == "920001.BJ"
    with pytest.raises(ValueError, match="沪深京"):
        wc.to_westock_symbol("00700.HK")


def test_lhb_tabs_requests_four_raw_json_tabs(monkeypatch, tmp_path):
    client = wc.WeStockJSClient(script=tmp_path / "unused.js")
    calls = []

    def fake_run(*args):
        calls.append(args)
        return [{"code": 0, "data": {"date": "2026-11-28", "jg": [], "yyb": []}}]

    monkeypatch.setattr(client, "_run", fake_run)
    payload = client.lhb_tabs(["jg", "bad", "yyb"], "2026-11-28")

    assert calls == [("lhb", "--tab", "jg,yyb", "--date", "2026-11-28")]
    assert payload["date"] == "2026-11-28"


def test_income_mapping_keeps_announce_date(monkeypatch):
    monkeypatch.setattr(wp, "cn_today", lambda: date(2026, 11, 30))
    fake = _FakeClient([_RAW_INCOME])
    frame = WeStockProvider(fake).get_financials("income", ["600519.SH"], latest_only=True)
    row = frame.to_dicts()[0]

    assert fake.calls == [("lrb", ["600519.SH"], 1)]
    assert row["symbol"] == "600519.SH"
    assert row["period_end"] == "2025-12-31"
    assert row["announce_date"] == "2026-04-17"
    assert row["revenue"] == pytest.approx(172054171890.91)
    assert row["net_income_attributable"] == pytest.approx(82320067101.68)
    assert row["basic_eps"] == pytest.approx(65.66)
    assert row["operating_profit"] == pytest.approx(114808950164.24)


def test_metrics_reuses_direct_eps_without_derived_ratios(monkeypatch):
    monkeypatch.setattr(wp, "cn_today", lambda: date(2026, 11, 30))
    fake = _FakeClient([_RAW_INCOME])
    row = WeStockProvider(fake).get_financials("metrics", ["600519.SH"]).to_dicts()[0]

    assert row["eps_basic"] == pytest.approx(65.66)
    assert row["eps_diluted"] == pytest.approx(65.66)
    assert "roe" not in row and "gross_margin" not in row


def test_history_limit_and_non_supported_shares(monkeypatch):
    monkeypatch.setattr(wp, "cn_today", lambda: date(2026, 11, 30))
    fake = _FakeClient([_RAW_INCOME])
    provider = WeStockProvider(fake)

    provider.get_financials("income", ["600519.SH"], latest_only=False)
    assert fake.calls[-1] == ("lrb", ["600519.SH"], wp._HISTORY_PERIODS)
    assert provider.get_financials("shares", ["600519.SH"]).is_empty()


def test_future_announcement_is_rejected(monkeypatch):
    monkeypatch.setattr(wp, "cn_today", lambda: date(2026, 3, 31))
    frame = WeStockProvider(_FakeClient([_RAW_INCOME])).get_financials(
        "income", ["600519.SH"]
    )
    assert frame.is_empty()


def test_manifest_declares_financial_only():
    manifest_path = Path(wp.__file__).with_name("plugin.yaml")
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    assert manifest["name"] == "westock"
    assert manifest["datasets"] == ["financial"]


def test_research_lhb_is_not_a_routed_dataset():
    provider = WeStockProvider(_FakeClient())
    assert provider.dragon_tiger_raw("jg", "2026-11-30")["jg"] == [["sample"]]
    research = provider.dragon_tiger_research("2026-11-30")
    assert set(research) == {"date", "jg", "yyb", "gslmr", "gslxw"}
    out = provider.test_dataset("daily", ["600519.SH"])
    assert out["rows"] == 0
    assert "TickFlow" in out["error"]
