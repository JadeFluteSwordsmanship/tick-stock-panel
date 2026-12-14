"""标的维表按交易所同步时的 fail-closed 回归。

背景: 2026-12-11 的盘前同步里 SZ 一次瞬时失败, 而维表是整表覆盖写,
结果只剩 SH+BJ (2828 行), 深市 ~3100 只标的的 name / 股本字段全丢 ——
自选页 556 只里有 305 只只剩代码, 监控播报同样缺股票名称。
"""
from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from app.services import instrument_sync as isync


def _item(symbol: str, name: str) -> dict:
    code, exchange = symbol.split(".")
    return {
        "symbol": symbol, "name": name, "code": code, "exchange": exchange,
        "region": "CN", "type": "stock",
        "ext": {
            "type": "cn_equity", "listing_date": "2000-01-01",
            "total_shares": 1.0e9, "float_shares": 8.0e8,
            "tick_size": 0.01, "limit_up": 11.0, "limit_down": 9.0,
        },
    }


class _FakeExchanges:
    def __init__(self, payload: dict[str, list[dict]]):
        self.payload = payload
        self.calls: list[str] = []

    def get_instruments(self, exchange: str, instrument_type: str = "stock"):
        self.calls.append(exchange)
        if exchange not in self.payload:
            raise RuntimeError(f"upstream {exchange} timeout")
        return self.payload[exchange]


class _FakeClient:
    def __init__(self, payload: dict[str, list[dict]]):
        self.exchanges = _FakeExchanges(payload)


def _fake_tickflow(monkeypatch, payload: dict[str, list[dict]]) -> _FakeClient:
    client = _FakeClient(payload)
    monkeypatch.setattr(isync, "_fetch_instruments_via_provider", lambda: None)
    monkeypatch.setattr(isync, "get_client", lambda: client)
    monkeypatch.setattr(isync.tf_client, "current_mode", lambda: "free")
    return client


def _write_existing(data_dir: Path) -> None:
    out = data_dir / "instruments"
    out.mkdir(parents=True, exist_ok=True)
    pl.DataFrame({
        "symbol": ["600000.SH", "000001.SZ", "920001.BJ"],
        "name": ["浦发银行", "平安银行", "北交测试"],
        "code": ["600000", "000001", "920001"],
        "exchange": ["SH", "SZ", "BJ"],
        "region": ["CN", "CN", "CN"],
        "type": ["stock", "stock", "stock"],
        "listing_date": ["1999-11-10", "1991-04-03", "2024-01-01"],
        "total_shares": [2.9e10, 1.9e10, 1.0e8],
        "float_shares": [2.9e10, 1.9e10, 1.0e8],
        "tick_size": [0.01, 0.01, 0.01],
        "limit_up": [11.0, 12.0, 13.0],
        "limit_down": [9.0, 10.0, 11.0],
        "as_of": [None, None, None],
    }).with_columns(pl.col("as_of").cast(pl.Date)).write_parquet(out / "instruments.parquet")


def _read(data_dir: Path) -> pl.DataFrame:
    return pl.read_parquet(data_dir / "instruments" / "instruments.parquet", glob=False)


def test_sz_failure_keeps_existing_sz_names_and_shares(tmp_path, monkeypatch):
    _write_existing(tmp_path)
    _fake_tickflow(monkeypatch, {
        "SH": [_item("600000.SH", "浦发银行")],
        "BJ": [_item("920001.BJ", "北交测试")],
    })

    assert isync.sync_instruments(tmp_path) == 3

    df = _read(tmp_path)
    by_symbol = {row["symbol"]: row for row in df.to_dicts()}
    assert by_symbol["000001.SZ"]["name"] == "平安银行"
    assert by_symbol["000001.SZ"]["float_shares"] == pytest.approx(1.9e10)
    assert by_symbol["600000.SH"]["total_shares"] == pytest.approx(1.0e9)  # 新数据覆盖旧值
    assert df["exchange"].value_counts().sort("exchange")["exchange"].to_list() == ["BJ", "SH", "SZ"]


def test_all_exchanges_fail_leaves_existing_table_untouched(tmp_path, monkeypatch):
    _write_existing(tmp_path)
    _fake_tickflow(monkeypatch, {})
    before = _read(tmp_path)

    assert isync.sync_instruments(tmp_path) == 0
    assert _read(tmp_path).equals(before)


def test_full_success_replaces_table_and_drops_delisted(tmp_path, monkeypatch):
    _write_existing(tmp_path)
    _fake_tickflow(monkeypatch, {
        "SH": [_item("600000.SH", "浦发银行")],
        "SZ": [_item("000001.SZ", "平安银行")],
        "BJ": [_item("920001.BJ", "北交测试")],
    })

    assert isync.sync_instruments(tmp_path) == 3
    df = _read(tmp_path)
    assert set(df["symbol"].to_list()) == {"600000.SH", "000001.SZ", "920001.BJ"}


def test_first_sync_with_partial_success_does_not_crash(tmp_path, monkeypatch):
    _fake_tickflow(monkeypatch, {"SH": [_item("600000.SH", "浦发银行")]})

    assert isync.sync_instruments(tmp_path) == 1
    assert _read(tmp_path)["symbol"].to_list() == ["600000.SH"]


def test_custom_provider_path_skips_exchange_retain(tmp_path, monkeypatch):
    """自定义日K源一次给全量, 不走交易所粒度合并。"""
    _write_existing(tmp_path)
    rows = [{
        "symbol": "600000.SH", "name": "浦发银行", "code": "600000",
        "exchange": "SH", "region": "CN", "type": "stock",
        "listing_date": None, "total_shares": None, "float_shares": None,
        "tick_size": None, "limit_up": None, "limit_down": None,
    }]
    monkeypatch.setattr(isync, "_fetch_instruments_via_provider", lambda: rows)

    assert isync.sync_instruments(tmp_path) == 1
    assert _read(tmp_path)["symbol"].to_list() == ["600000.SH"]
