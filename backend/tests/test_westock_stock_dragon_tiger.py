"""WeStock 个股龙虎榜明细测试（离线）。"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.plugins.westock.client import WeStockCLIClient, WeStockError
from app.services import westock_stock_dragon_tiger as wsdt


def _row(
    *,
    reason: str,
    day: str = "2026-11-30",
    code: str = "sz300339",
    rank_base: int = 1,
) -> dict:
    details = [
        {
            "RankType": "买入营业部排行榜",
            "Reason": reason,
            "Rank": rank_base,
            "Name": "深股通专用",
            "Buy": "239231521.79",
            "Sell": "80789462.28",
            "HotMoneyTags": "北向资金",
        },
        {
            "RankType": "卖出营业部排行榜",
            "Reason": reason,
            "Rank": rank_base,
            "Name": "机构专用",
            "Buy": "10000000",
            "Sell": "90000000",
            "HotMoneyTags": "",
        },
    ]
    return {
        "LhbInfos": json.dumps(
            [
                {
                    "Reason": reason,
                    "TotalBuy": "574097900.76",
                    "TotalSell": "375574747.42",
                    "NetBuy": "198523153.34",
                }
            ],
            ensure_ascii=False,
        ),
        "LhbTradingDetails": json.dumps(details, ensure_ascii=False),
        "NetBuy": "198523153.34",
        "Reason": reason,
        "TotalBuy": "574097900.76",
        "TotalSell": "375574747.42",
        "closePrice": 41.63,
        "code": code,
        "date": day,
        "name": "润和软件",
    }


def test_cli_client_uses_json_stock_lhb_command(tmp_path, monkeypatch):
    executable = tmp_path / "westock"
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)
    captured: list[list[str]] = []

    def fake_run(command, **kwargs):
        captured.append(command)
        return SimpleNamespace(returncode=0, stdout=json.dumps([_row(reason="涨幅达15%")]), stderr="")

    monkeypatch.setattr("app.plugins.westock.client.subprocess.run", fake_run)
    rows = WeStockCLIClient(executable=executable).stock_lhb("300339.SZ", "2026-11-30")

    assert len(rows) == 1
    assert captured == [
        [str(executable.resolve()), "--json", "fund", "lhb", "sz300339", "--date", "2026-11-30"]
    ]


def test_cli_client_rejects_non_list_json(tmp_path, monkeypatch):
    executable = tmp_path / "westock"
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.setattr(
        "app.plugins.westock.client.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="{}", stderr=""),
    )
    with pytest.raises(WeStockError, match="不是列表"):
        WeStockCLIClient(executable=executable).stock_lhb("300339.SZ", "2026-11-30")


def test_normalize_groups_multiple_reasons_and_sides(monkeypatch):
    monkeypatch.setattr(wsdt, "cn_today", lambda: date(2026, 11, 30))
    raw = [
        _row(reason="日收盘价涨幅达15%"),
        _row(reason="连续3个交易日内日收盘价格涨幅偏离值累计达30%"),
    ]
    payload = wsdt.normalize_stock_payload(
        raw,
        symbol="300339.SZ",
        expected=date(2026, 11, 30),
    )

    assert payload["state"] == "ok"
    assert payload["symbol"] == "300339.SZ"
    assert payload["source_code"] == "sz300339"
    assert payload["name"] == "润和软件"
    assert payload["close_price"] == pytest.approx(41.63)
    assert payload["reason_count"] == 2
    first = payload["reasons"][0]
    assert first["total_buy"] == pytest.approx(574097900.76)
    assert first["net_buy"] == pytest.approx(198523153.34)
    assert first["buyers"][0] == {
        "rank": 1,
        "name": "深股通专用",
        "buy_amount": pytest.approx(239231521.79),
        "sell_amount": pytest.approx(80789462.28),
        "net_amount": pytest.approx(158442059.51),
        "hot_money_tags": "北向资金",
    }
    assert first["sellers"][0]["name"] == "机构专用"
    assert first["sellers"][0]["net_amount"] == pytest.approx(-80000000)


def test_normalize_rejects_future_mismatched_date_and_symbol(monkeypatch):
    monkeypatch.setattr(wsdt, "cn_today", lambda: date(2026, 11, 30))
    with pytest.raises(wsdt.WeStockStockResearchError, match="未来日期"):
        wsdt.normalize_stock_payload(
            [_row(reason="测试", day="2026-12-01")],
            symbol="300339.SZ",
            expected=date(2026, 11, 30),
        )
    with pytest.raises(wsdt.WeStockStockResearchError, match="不一致"):
        wsdt.normalize_stock_payload(
            [_row(reason="测试", day="2026-11-29")],
            symbol="300339.SZ",
            expected=date(2026, 11, 30),
        )
    with pytest.raises(wsdt.WeStockStockResearchError, match="请求股票"):
        wsdt.normalize_stock_payload(
            [_row(reason="测试", code="sh600519")],
            symbol="300339.SZ",
            expected=date(2026, 11, 30),
        )


class _FakeClient:
    calls: ClassVar[list[tuple[str, str]]] = []
    rows: ClassVar[list[dict]] = []

    def stock_lhb(self, symbol: str, day: str) -> list[dict]:
        self.calls.append((symbol, day))
        return self.rows


def test_historical_response_is_cached(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(wsdt, "cn_today", lambda: date(2026, 12, 1))
    monkeypatch.setattr(wsdt, "cli_availability", lambda: (True, "ok"))
    _FakeClient.calls = []
    _FakeClient.rows = [_row(reason="日收盘价涨幅达15%")]
    monkeypatch.setattr(wsdt, "WeStockCLIClient", _FakeClient)

    first = wsdt.get_westock_stock_dragon_tiger(
        tmp_path,
        "300339.SZ",
        date(2026, 11, 30),
    )
    assert first["state"] == "ok"
    assert _FakeClient.calls == [("300339.SZ", "2026-11-30")]
    cache = (
        tmp_path
        / "westock_stock_dragon_tiger"
        / "date=2026-11-30"
        / "symbol=300339.SZ.json"
    )
    assert json.loads(cache.read_text(encoding="utf-8"))["reason_count"] == 1

    _FakeClient.calls = []
    second = wsdt.get_westock_stock_dragon_tiger(
        tmp_path,
        "300339.SZ",
        date(2026, 11, 30),
    )
    assert second["state"] == "ok"
    assert _FakeClient.calls == []


def test_source_unavailable_future_and_no_data(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(wsdt, "cn_today", lambda: date(2026, 11, 30))
    monkeypatch.setattr(wsdt, "cli_availability", lambda: (False, "CLI missing"))

    unavailable = wsdt.get_westock_stock_dragon_tiger(
        tmp_path,
        "300339.SZ",
        date(2026, 11, 30),
    )
    assert unavailable["state"] == "source_unavailable"
    assert unavailable["message"] == "CLI missing"

    future = wsdt.get_westock_stock_dragon_tiger(
        tmp_path,
        "300339.SZ",
        date(2026, 12, 1),
    )
    assert future["state"] == "no_data"
    assert "晚于" in future["message"]

    monkeypatch.setattr(wsdt, "cli_availability", lambda: (True, "ok"))
    _FakeClient.rows = []
    monkeypatch.setattr(wsdt, "WeStockCLIClient", _FakeClient)
    no_data = wsdt.get_westock_stock_dragon_tiger(
        tmp_path,
        "300339.SZ",
        date(2026, 11, 30),
    )
    assert no_data["state"] == "no_data"
    assert "无龙虎榜" in no_data["message"]


def test_market_recap_stock_endpoint_validates_and_forwards(tmp_path: Path, monkeypatch):
    from app.api.market_recap import router

    calls: list[tuple[Path, str, date]] = []

    def fake_get(data_dir: Path, symbol: str, target: date) -> dict:
        calls.append((data_dir, symbol, target))
        return {"state": "ok", "symbol": symbol, "trade_date": target.isoformat(), "reasons": []}

    monkeypatch.setattr(wsdt, "get_westock_stock_dragon_tiger", fake_get)
    app = FastAPI()
    app.include_router(router)
    app.state.repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    client = TestClient(app)

    response = client.get(
        "/api/market-recap/westock-dragon-tiger/stock",
        params={"symbol": "300339.SZ", "date": "2026-11-30"},
    )
    assert response.status_code == 200
    assert response.json()["trade_date"] == "2026-11-30"
    assert calls == [(tmp_path, "300339.SZ", date(2026, 11, 30))]

    invalid = client.get(
        "/api/market-recap/westock-dragon-tiger/stock",
        params={"symbol": "300339.SZ", "date": "20261130"},
    )
    assert invalid.status_code == 400
