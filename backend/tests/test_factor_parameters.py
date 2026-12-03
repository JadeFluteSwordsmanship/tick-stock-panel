"""自定义因子参数化 (formula template + parameters) 契约测试。

覆盖: 参数规范化 fail-closed、DSL/T2 两种编译层的绑定、参数进入 FactorSpec、
物化链路按参数取值、以及 validate / custom create / update 的 API 透传
(改参数即重新编译 + 版本提升 + 回草稿, 一步完成重新注册)。
"""
from __future__ import annotations

import json
import math
from datetime import date, timedelta

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import factors as factors_api
from app.factors import store
from app.factors.dsl import FACTOR_COLUMN, compile_formula
from app.factors.parameters import normalize_parameters
from app.factors.py_expr import compile_python_expression
from app.factors.registry import get_factor, unregister_factor
from app.strategy.scoring import materialize_scoring_columns


def _frame(n: int = 30) -> pl.DataFrame:
    rows = []
    for i in range(n):
        # 非整数周期波动 + 缓慢抬升: rolling_max 的窗口长度会真实改变结果
        close = 10.0 + 2.0 * math.sin(i / 3.7) + 0.03 * i
        rows.append({
            "symbol": "A", "date": date(2026, 1, 1) + timedelta(days=i),
            "close": close, "high": close + 0.3, "low": close - 0.3,
            "volume": float(1e5 + (i % 5) * 1e4),
        })
    return pl.DataFrame(rows).sort(["symbol", "date"])


# ── 参数规范化 ────────────────────────────────────────────

def test_normalize_parameters_accepts_and_coerces() -> None:
    assert normalize_parameters(None) == {}
    assert normalize_parameters({"n_peak": 60, "center": 0.6}) == {"n_peak": 60.0, "center": 0.6}


@pytest.mark.parametrize("bad, fragment", [
    ({"close": 5}, "重名"),
    ({"ts_mean": 5}, "重名"),
    ({"pl": 5}, "重名"),
    ({"1bad": 3}, "非法"),
    ({"x": math.inf}, "有限数字"),
    ({"x": math.nan}, "有限数字"),
    ({"x": "abc"}, "必须是数字"),
    ({"x": True}, "必须是数字"),
])
def test_normalize_parameters_fail_closed(bad, fragment) -> None:
    with pytest.raises(ValueError, match=fragment):
        normalize_parameters(bad)


def test_normalize_parameters_count_limit() -> None:
    with pytest.raises(ValueError, match="不能超过"):
        normalize_parameters({f"p{i}": 1 for i in range(30)})


# ── 编译层绑定 ────────────────────────────────────────────

def test_dsl_parameters_change_window_and_values() -> None:
    frame = _frame()
    outputs = {}
    for n in (5, 10):
        compiled = compile_formula("close / ts_mean(close, n)", parameters={"n": n})
        assert compiled.ok, [e.message for e in compiled.errors]
        assert compiled.dependencies == frozenset({"close"})
        assert compiled.warmup_bars == n + 1
        outputs[n] = compiled.frame_transform(frame)[FACTOR_COLUMN].to_list()
    assert outputs[5][12] != outputs[10][12]
    assert outputs[5][12] is not None and math.isfinite(outputs[5][12])


def test_dsl_unbound_parameter_is_unknown_identifier() -> None:
    compiled = compile_formula("close / ts_mean(close, n)")
    assert not compiled.ok
    assert compiled.errors[0].code == "E001"


T2_PARAMETRIC = """
hhv = ctx.col("close").rolling_max(window_size=n_peak).over("symbol")
u = (ctx.col("close") / hhv - center_depth) / width_depth
(-(u*u)).exp()
"""


def test_t2_parameters_bind_in_window_and_arithmetic() -> None:
    frame = _frame(90)
    results = {}
    for n_peak, center in ((20, 0.60), (40, 0.60), (20, 0.80)):
        compiled = compile_python_expression(
            T2_PARAMETRIC, {"n_peak": n_peak, "center_depth": center, "width_depth": 0.08}
        )
        assert compiled.ok, [e.message for e in compiled.errors]
        assert compiled.dependencies == frozenset({"close"})
        assert compiled.warmup_bars == n_peak + 1  # 窗口参数被 window_warmup 读到
        results[(n_peak, center)] = compiled.frame_transform(frame)[FACTOR_COLUMN].to_list()
    def differs(a, b) -> bool:
        return any(x != y for x, y in zip(a, b, strict=True) if x is not None and y is not None)

    assert differs(results[(20, 0.60)], results[(40, 0.60)])  # 窗口参数生效
    assert differs(results[(20, 0.60)], results[(20, 0.80)])  # 算术参数生效


def test_t2_integer_parameter_usable_as_window_size() -> None:
    compiled = compile_python_expression(
        "ctx.col('close').rolling_max(window_size=n_peak).over('symbol')", {"n_peak": 60}
    )
    assert compiled.ok, [e.message for e in compiled.errors]


def test_t2_invalid_parameters_fail_closed() -> None:
    compiled = compile_python_expression(T2_PARAMETRIC, {"close": 3})
    assert not compiled.ok
    assert compiled.errors[0].code == "E216"


# ── 定义 → 注册表 → 物化 ──────────────────────────────────

def _definition(fid: str, parameters: dict, version: int = 1) -> dict:
    return {
        "id": fid, "kind": "custom", "version": version, "label": fid,
        "group": "测试", "formula": "close / ts_mean(close, n)",
        "lang": "dsl", "parameters": parameters, "description": "",
        "direction": "none", "status": "draft", "archived": False,
    }


def test_to_spec_carries_parameters() -> None:
    definition = _definition("uf_param_spec", {"n": 5})
    spec = store.to_spec(definition)
    assert dict(spec.parameters) == {"n": 5.0}
    assert spec.warmup_bars == 6
    definition["parameters"] = {"n": 10}
    assert store.to_spec(definition).warmup_bars == 11


def test_materialize_uses_registered_parameters() -> None:
    fid = "uf_param_materialize"
    try:
        store.register_definition(_definition(fid, {"n": 5}))
        first = materialize_scoring_columns(_frame(40), [fid])[fid].to_list()
        store.register_definition(_definition(fid, {"n": 10}, version=2))
        second = materialize_scoring_columns(_frame(40), [fid])[fid].to_list()
        assert dict(get_factor(fid).parameters) == {"n": 10.0}
        assert first[20] != second[20]
    finally:
        unregister_factor(fid)


def test_materialize_cache_key_includes_parameters(monkeypatch) -> None:
    """同公式/同版本、仅参数不同 → 内容寻址缓存键必须不同。

    否则通过界面调参 (或直接改 JSON 不升版本) 会命中旧参数的缓存列。
    """
    from app.factors import materialize_cache
    from app.strategy import scoring

    seen: list[str] = []

    def spy(factor_id, formula_text, version, frame, dependency_columns):
        seen.append(formula_text)
        return None

    monkeypatch.setattr(materialize_cache, "cache_key", spy)
    ids = ("uf_param_cache_a", "uf_param_cache_b")
    try:
        for fid, n in zip(ids, (5, 10), strict=True):
            store.register_definition(_definition(fid, {"n": n}))
            scoring.materialize_scoring_columns(_frame(60), [fid])
        assert len(seen) == 2
        assert seen[0] != seen[1]
        assert "'n', 5.0" in seen[0]
        assert "'n', 10.0" in seen[1]
    finally:
        for fid in ids:
            unregister_factor(fid)


# ── API 透传 ──────────────────────────────────────────────

class _Repo:
    def __init__(self, data_dir) -> None:
        self.store = type("Store", (), {"data_dir": data_dir})()


def _client(tmp_path) -> TestClient:
    app = FastAPI()
    app.include_router(factors_api.router)
    app.state.repo = _Repo(tmp_path)
    return TestClient(app)


def test_validate_api_binds_parameters() -> None:
    app = FastAPI()
    app.include_router(factors_api.router)
    client = TestClient(app)
    for n, warmup in ((5, 6), (12, 13)):
        response = client.post("/api/factors/validate", json={
            "formula": "close / ts_mean(close, n)", "parameters": {"n": n},
        })
        assert response.status_code == 200, response.text
        assert response.json()["ok"] is True
        assert response.json()["warmup_bars"] == warmup


def test_validate_api_rejects_reserved_parameter() -> None:
    app = FastAPI()
    app.include_router(factors_api.router)
    response = TestClient(app).post("/api/factors/validate", json={
        "formula": "close", "parameters": {"close": 3},
    })
    assert response.status_code == 400


def test_custom_create_update_parameters(tmp_path, monkeypatch) -> None:
    """改参数 → update 一步完成重新编译 + 版本提升 + 回草稿 + 落盘。"""
    monkeypatch.setattr(factors_api, "_trial_nonempty", lambda *args, **kwargs: None)
    client = _client(tmp_path)
    fid = "uf_param_roundtrip"
    try:
        created = client.post("/api/factors/custom", json={
            "id": fid, "label": "参数化", "formula": "close / ts_mean(close, n)",
            "parameters": {"n": 5}, "direction": "none",
        })
        assert created.status_code == 200, created.text
        assert created.json()["version"] == 1
        path = tmp_path / "user_data" / "custom_factors" / f"{fid}.json"
        assert json.loads(path.read_text())["parameters"] == {"n": 5.0}

        updated = client.post(f"/api/factors/custom/{fid}/update", json={
            "label": "参数化", "formula": "close / ts_mean(close, n)",
            "parameters": {"n": 10}, "direction": "none",
        })
        assert updated.status_code == 200, updated.text
        assert updated.json()["version"] == 2
        assert updated.json()["status"] == "draft"
        assert json.loads(path.read_text())["parameters"] == {"n": 10.0}
        assert dict(get_factor(fid).parameters) == {"n": 10.0}
        assert get_factor(fid).warmup_bars == 11
    finally:
        unregister_factor(fid)
