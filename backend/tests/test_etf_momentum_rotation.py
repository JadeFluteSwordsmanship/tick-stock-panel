"""ETF 一月动量轮动策略 — 纯决策逻辑 / 信号矩阵 / 源码安全契约。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from app.strategy.ai_generator import AIStrategyGenerator

ROOT = Path(__file__).resolve().parents[2]
STRATEGY_PATH = ROOT / "data" / "strategies" / "custom" / "custom_etf_momentum_rotation.py"
# 策略文件存放于独立私有 data 仓库; 主仓全新 clone 未挂载 data 时跳过这组契约测试。
pytestmark = pytest.mark.skipif(
    not STRATEGY_PATH.is_file(), reason="ETF 轮动策略在私有 data 仓库中, 当前环境未挂载"
)


@pytest.fixture(scope="module")
def strategy():
    spec = importlib.util.spec_from_file_location("custom_etf_momentum_rotation", STRATEGY_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class _FakeMarket:
    def __init__(self, dates, symbols, closes):
        self.timestamp_labels = tuple(dates)
        self.symbols = tuple(symbols)
        self.close = np.asarray(closes, dtype=np.float64)

    @property
    def shape(self):
        return self.close.shape


DATES = [f"2026-01-{day:02d}" for day in [5, 6, 7, 8, 9, 12, 13, 14]]
SYMBOLS = ["159952.SZ", "159660.SZ", "513870.SH", "159941.SZ"]


def _closes(*, gem_trend=1.0, nas_trend=1.0):
    """8 天 × 4 标的收盘价矩阵；gem/nas_trend 控制末端斜率。"""
    base = {
        "159952.SZ": 2.0, "159660.SZ": 2.0, "513870.SH": 2.0, "159941.SZ": 2.0,
    }
    out = []
    for index in range(len(DATES)):
        row = []
        for symbol in SYMBOLS:
            slope = gem_trend if symbol == "159952.SZ" else nas_trend if symbol == "159660.SZ" else 1.0
            row.append(base[symbol] + 0.01 * index * slope)
        out.append(row)
    return out


def _patch_sources(monkeypatch, module, *, index_slope, premium=None):
    """注入确定性的指数序列与溢价序列, 不依赖本地 parquet。"""
    index_days = DATES[:]
    index_closes = np.array([3000.0 + 10.0 * index * index_slope for index in range(len(DATES))])
    if premium is None:
        premium = {day: {
            "159660.SZ": 1.0, "513870.SH": 1.5, "159941.SZ": 2.0,
        } for day in DATES}
    monkeypatch.setattr(module, "_load_index_series", lambda: (index_days, index_closes))
    monkeypatch.setattr(module, "_load_premium_series", lambda: (sorted(premium), premium))


def test_source_passes_ai_strategy_safety_and_entrypoint():
    code = STRATEGY_PATH.read_text(encoding="utf-8")
    result = AIStrategyGenerator(execution_backend="matrix_native").validate_code(code)
    assert result["valid"] is True, result["error"]
    assert result["meta"]["asset_types"] == ["etf"]
    assert result["meta"]["timeframes"] == ["1d"]


def test_decide_rotation_three_branches(strategy):
    decide = strategy.decide_rotation
    assert decide(0.10, 0.05, 0.01) == "gem"
    assert decide(0.02, 0.09, 0.01) == "nasdaq"
    assert decide(0.01, 0.02, 0.09) is None       # 上证指数最强 → 空仓
    assert decide(0.05, 0.05, 0.01) is None       # 并列不视为「最大」
    assert decide(None, 0.09, 0.01) is None
    assert decide(float("nan"), 0.09, 0.01) is None
    assert decide(-0.01, -0.02, -0.03) == "gem"   # 默认不要求绝对动量为正
    assert decide(-0.01, -0.02, -0.03, True) is None


def test_bar_return_and_index_return_at(strategy):
    values = np.array([10.0, 11.0, 12.0, 13.0, 14.0, 15.0])
    assert strategy.bar_return(values, 5, 5) == pytest.approx(0.5)
    assert strategy.bar_return(values, 4, 5) is None
    assert strategy.bar_return(np.array([1.0, float("nan")]), 1, 1) is None
    days = ["2026-01-05", "2026-01-06", "2026-01-07"]
    closes = np.array([100.0, 110.0, 121.0])
    assert strategy.index_return_at(days, closes, "2026-01-07", 2) == pytest.approx(0.21)
    assert strategy.index_return_at(days, closes, "2026-01-08", 2) is None


def test_pick_lowest_premium_and_staleness(strategy):
    by_day = {
        "2026-01-05": {"159660.SZ": 5.0, "513870.SH": 2.0, "159941.SZ": 3.0},
        "2026-01-06": {"159660.SZ": 1.0, "513870.SH": 1.0, "159941.SZ": 9.0},
        "2026-01-07": {"159660.SZ": None, "513870.SH": 4.0},
    }
    days = sorted(by_day)
    assert strategy.pick_lowest_premium(by_day, days, "2026-01-05", 0) == "513870.SH"
    # 溢价并列时按 NASDAQ_ETFS 声明顺序兜底, 不随字典顺序漂移
    assert strategy.pick_lowest_premium(by_day, days, "2026-01-06", 0) == "159660.SZ"
    assert strategy.pick_lowest_premium(by_day, days, "2026-01-07", 0) == "513870.SH"
    assert strategy.pick_lowest_premium(by_day, days, "2026-01-08", 1) == "513870.SH"
    assert strategy.pick_lowest_premium(by_day, days, "2026-01-08", 0) is None
    assert strategy.pick_lowest_premium({}, [], "2026-01-08", 5) is None


def test_compute_signals_gem_winner_emits_single_entry_and_rotation_exit(
    strategy, monkeypatch,
):
    _patch_sources(monkeypatch, strategy, index_slope=0.01)
    market = _FakeMarket(DATES, SYMBOLS, _closes(gem_trend=5.0, nas_trend=1.0))
    signals = strategy.MATRIX_STRATEGY.compute_signals(market, {"lookback": 5})
    assert signals.shape == market.shape
    target = SYMBOLS.index("159952.SZ")
    assert signals.entry[-1].sum() == 1 and signals.entry[-1][target] == 1
    assert signals.exit[-1][target] == 0
    assert signals.exit[-1].sum() == len(SYMBOLS) - 1
    assert signals.score[-1][target] > 0
    assert signals.entry_signal_ids == ("signal_etf_rotation_entry",)
    assert signals.exit_signal_ids == ("signal_etf_rotation_exit",)
    # 暖机不足的前 5 根一律空仓 (全部离场, 无入场)
    assert signals.entry[:5].sum() == 0
    assert (signals.exit[:5] == 1).all()


def test_compute_signals_benchmark_winner_goes_cash(strategy, monkeypatch):
    _patch_sources(monkeypatch, strategy, index_slope=4.0)
    market = _FakeMarket(DATES, SYMBOLS, _closes(gem_trend=0.1, nas_trend=0.2))
    signals = strategy.MATRIX_STRATEGY.compute_signals(market, {"lookback": 5})
    assert signals.entry.sum() == 0
    assert (signals.exit == 1).all()


def test_compute_signals_fail_closed_on_missing_premium(strategy, monkeypatch):
    _patch_sources(monkeypatch, strategy, index_slope=0.01, premium={})
    market = _FakeMarket(DATES, SYMBOLS, _closes(gem_trend=5.0, nas_trend=1.0))
    signals = strategy.MATRIX_STRATEGY.compute_signals(market, {"lookback": 5})
    assert signals.entry.sum() == 0
    assert (signals.exit == 1).all()


def test_compute_signals_rejects_bad_params(strategy, monkeypatch):
    _patch_sources(monkeypatch, strategy, index_slope=0.01)
    market = _FakeMarket(DATES, SYMBOLS, _closes())
    with pytest.raises(ValueError):
        strategy.MATRIX_STRATEGY.compute_signals(market, {"lookback": 1})
