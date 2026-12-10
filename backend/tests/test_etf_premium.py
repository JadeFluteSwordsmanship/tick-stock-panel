"""ETF 溢折率研究扩展表 — 归一化/fail-closed/落盘/API 回归。"""
from __future__ import annotations

import datetime
import json

import polars as pl
import pytest

from app.api import etf_research
from app.services import etf_premium

TODAY = datetime.date(2026, 12, 10)


@pytest.fixture(autouse=True)
def _fixed_today(monkeypatch):
    monkeypatch.setattr(etf_premium, "cn_today", lambda: TODAY)
    monkeypatch.setattr(etf_research, "cn_today", lambda: TODAY)


NAV_PAYLOAD = [
    {"code": "sz159660", "date": "2026-12-08", "closePrice": 2.308, "nav": 1.9566},
    {"code": "sh513870", "date": "2026-12-08", "closePrice": 1.990, "nav": 1.6800},
    {"code": "sz159941", "date": "2026-12-08", "closePrice": 1.560, "nav": 1.3300},
    # 当日 NAV 未公布: WeStock 用收盘价占位, 必须剔除并由 overview 补齐
    {"code": "sz159660", "date": "2026-12-10", "closePrice": 2.251, "nav": 2.251},
    {"code": "sh513870", "date": "2026-12-10", "closePrice": 1.976, "nav": 1.976},
    {"code": "sz159941", "date": "2026-12-10", "closePrice": 1.555, "nav": 1.555},
    # 脏数据: 未来日期 / 非法代码 / 非数值 / 零净值
    {"code": "sz159660", "date": "2026-12-11", "closePrice": 2.3, "nav": 2.0},
    {"code": "xx999999", "date": "2026-12-08", "closePrice": 1.0, "nav": 1.0},
    {"code": "sz159660", "date": "2026-12-09", "closePrice": "bad", "nav": 2.0},
    {"code": "sz159660", "date": "2026-12-09", "closePrice": 2.3, "nav": 0.0},
]


def test_normalize_nav_rows_drops_placeholder_and_future_dates():
    rows, unpublished = etf_premium.normalize_nav_rows(
        NAV_PAYLOAD, start=datetime.date(2026, 12, 1), end=TODAY
    )
    assert unpublished == {"2026-12-10"}
    assert len(rows) == 3
    assert {row["symbol"] for row in rows} == set(etf_premium.NASDAQ_ETF_SYMBOLS)
    assert all(row["premium_source"] == "nav" for row in rows)
    by_symbol = {row["symbol"]: row for row in rows}
    assert by_symbol["159660.SZ"]["premium_pct"] == pytest.approx((2.308 / 1.9566 - 1) * 100)
    assert by_symbol["513870.SH"]["premium_pct"] < 20.0


def test_normalize_nav_rows_rejects_non_list_payload():
    assert etf_premium.normalize_nav_rows({"data": []}) == ([], set())


def test_normalize_overview_rows_requires_matching_date_and_finite_disc():
    payload = [
        {"code": "sz159660", "date": "2026-12-10", "etfDisc": 14.82},
        {"code": "sh513870", "date": "2026-12-10", "etfDisc": 15.63},
        {"code": "sz159941", "date": "2026-12-09", "etfDisc": 1.0},
        {"code": "sz159941", "date": "2026-12-10", "etfDisc": None},
    ]
    rows = etf_premium.normalize_overview_rows(payload, day="2026-12-10")
    assert [row["symbol"] for row in rows] == ["159660.SZ", "513870.SH"]
    assert all(row["premium_source"] == "overview" for row in rows)
    assert etf_premium.normalize_overview_rows(payload, day="2026-12-11") == []


class _FakeClient:
    def __init__(self, *, nav=None, overview=None):
        self.nav = nav if nav is not None else NAV_PAYLOAD
        self.overview = overview if overview is not None else {
            "2026-12-10": [
                {"code": "sz159660", "date": "2026-12-10", "etfDisc": 14.82},
                {"code": "sh513870", "date": "2026-12-10", "etfDisc": 15.63},
                {"code": "sz159941", "date": "2026-12-10", "etfDisc": 16.02},
            ]
        }
        self.calls: list[tuple] = []

    def etf_nav(self, symbols, start, end):
        self.calls.append(("nav", tuple(symbols), start, end))
        return self.nav

    def etf_overview(self, symbols, day):
        self.calls.append(("overview", tuple(symbols), day))
        return self.overview.get(day, [])


def test_sync_writes_timeseries_partitions_and_config(tmp_path):
    client = _FakeClient()
    result = etf_premium.sync_etf_premium(
        tmp_path,
        start=datetime.date(2026, 12, 1),
        end=TODAY,
        client=client,
    )
    assert result["dates_written"] == 2
    assert result["rows_written"] == 6
    assert result["nav_rows"] == 3 and result["overview_rows"] == 3
    assert result["nav_unpublished_dates"] == ["2026-12-10"]
    assert result["first_date"] == "2026-12-08" and result["last_date"] == "2026-12-10"
    assert ("nav", tuple(etf_premium.NASDAQ_ETF_SYMBOLS), "2026-12-01", "2026-12-10") in client.calls
    assert ("overview", tuple(etf_premium.NASDAQ_ETF_SYMBOLS), "2026-12-10") in client.calls

    frame = pl.read_parquet(
        tmp_path / "ext_data" / "etf_premium" / "timeseries" / "date=2026-12-10" / "part.parquet"
    )
    assert frame.height == 3
    by_symbol = dict(zip(frame["symbol"].to_list(), frame["premium_pct"].to_list()))
    assert by_symbol == {"159660.SZ": 14.82, "513870.SH": 15.63, "159941.SZ": 16.02}
    assert set(frame["premium_source"].to_list()) == {"overview"}

    config = json.loads((tmp_path / "ext_data" / "etf_premium" / "config.json").read_text())
    assert config["id"] == "etf_premium" and config["mode"] == "timeseries"
    assert any(field["name"] == "premium_pct" for field in config["fields"])


def test_sync_is_idempotent_on_config_and_partitions(tmp_path):
    client = _FakeClient()
    etf_premium.sync_etf_premium(tmp_path, start=datetime.date(2026, 12, 1), end=TODAY, client=client)
    again = etf_premium.sync_etf_premium(
        tmp_path, start=datetime.date(2026, 12, 1), end=TODAY, client=client
    )
    assert again["dates"] == 2 and again["rows_written"] == 6
    assert etf_premium.premium_status(tmp_path)["last_date"] == "2026-12-10"


def test_sync_rejects_reversed_range(tmp_path):
    with pytest.raises(ValueError):
        etf_premium.sync_etf_premium(
            tmp_path, start=TODAY, end=datetime.date(2026, 12, 1), client=_FakeClient()
        )


class _FakeRequest:
    def __init__(self, data_dir):
        store = type("_S", (), {"data_dir": data_dir})()
        repo = type("_R", (), {"store": store})()
        state = type("_St", (), {"repo": repo})()
        self.app = type("_A", (), {"state": state})()


def test_api_status_and_sync_endpoints(tmp_path, monkeypatch):
    monkeypatch.setattr(etf_research, "cli_availability", lambda: (True, "ok"))
    monkeypatch.setattr(
        etf_research.etf_premium, "sync_etf_premium",
        lambda data_dir, **kwargs: {"rows_written": 6, "root": str(data_dir)},
    )
    request = _FakeRequest(tmp_path)
    status = etf_research.premium_status(request)
    assert status["available"] is True and status["dates"] == 0
    out = etf_research.premium_sync(etf_research.PremiumSyncRequest(), request)
    assert out["rows_written"] == 6
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        etf_research.premium_sync(
            etf_research.PremiumSyncRequest(end=TODAY + datetime.timedelta(days=1)), request
        )
    assert exc.value.status_code == 400
