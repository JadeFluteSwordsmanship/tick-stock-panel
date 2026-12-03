"""ML 因子合成: 泄漏边界、fold 路由物化、fail-closed 与注册契约。"""
from __future__ import annotations

import json
import math
from datetime import date, timedelta
from itertools import pairwise

import numpy as np
import polars as pl
import pytest

from app.services import factor_synthesis as synth


def _dates(count: int) -> list[str]:
    start = date(2023, 1, 2)
    return [(start + timedelta(days=i)).isoformat() for i in range(count)]


def _panel(*, days: int = 420, symbols: int = 12) -> pl.DataFrame:
    """可复现的合成面板: open 单调缓涨 + 个股波动, 成员因子为可排序噪声。"""
    rng = np.random.default_rng(20261203)
    dates = _dates(days)
    rows = []
    for symbol_index in range(symbols):
        symbol = f"{600000 + symbol_index}.SH"
        base = 10.0 + symbol_index * 0.4
        for day_index, day in enumerate(dates):
            trend = base + 0.01 * day_index + 0.35 * math.sin(day_index / 6.0 + symbol_index)
            noise_a = float(rng.normal(0, 0.6))
            noise_b = float(rng.normal(0, 0.6))
            rows.append({
                "symbol": symbol,
                "date": day,
                "open": round(trend, 4),
                "close": round(trend + 0.02, 4),
                "fa": noise_a + 0.01 * day_index,
                "fb": noise_b - 0.01 * day_index,
            })
    return pl.DataFrame(rows).sort(["symbol", "date"])


def _config(**overrides) -> synth.SynthesisConfig:
    params = dict(
        members=("fa", "fb"),
        model="ridge",
        holding_days=3,
        train_window=120,
        oos_window=40,
        embargo=1,
        lookback_days=420,
    )
    params.update(overrides)
    return synth.SynthesisConfig(**params)


def test_plan_folds_is_purged_and_contiguous():
    config = _config()
    dates = _dates(420)
    folds = synth.plan_folds(dates, config)
    assert folds
    index = {day: i for i, day in enumerate(dates)}
    # 标签最后可用日 = n-1-(1+holding_days); 所有 OOS 都必须在该边界内。
    label_last = len(dates) - 1 - (1 + config.holding_days)
    for fold in folds:
        assert index[fold.oos_end] <= label_last
        assert fold.train_end < fold.oos_start
        # train_end 与 oos_start 之间恰好留出 purge 根, 训练标签窗口不会碰到 OOS。
        assert index[fold.oos_start] - index[fold.train_end] - 1 == config.purge
        assert config.purge == config.holding_days + 1 + config.embargo
    for left, right in pairwise(folds):
        assert index[left.oos_end] + 1 == index[right.oos_start]


def test_default_windows_produce_folds_with_one_year_of_data():
    """本机实测只有 247 个交易日; 默认参数必须仍能切出多折 OOS。

    早期默认 250/60 在这种数据长度下 first_oos 已越过 label_last, 零折直接失败。
    """
    config = synth.SynthesisConfig(members=("fa", "fb"))
    assert (config.train_window, config.oos_window) == (120, 40)
    folds = synth.plan_folds(_dates(247), config)
    assert len(folds) >= 2
    assert folds[-1].oos_end <= _dates(247)[247 - 1 - (1 + config.holding_days)]


def test_plan_folds_rejects_bad_config():
    with pytest.raises(ValueError, match="成员因子"):
        synth.plan_folds(_dates(400), _config(members=("fa",)))
    with pytest.raises(ValueError, match="holding_days"):
        synth.plan_folds(_dates(400), _config(holding_days=90))


def test_label_is_forward_and_aligned_with_next_open():
    frame = synth.build_training_frame(_panel(days=30, symbols=2), _config(holding_days=3))
    one = frame.filter(pl.col("symbol") == "600000.SH").sort("date")
    opens = one["open"].to_list()
    labels = one["__label"].to_list()
    # T 日标签 = open[T+4] / open[T+1] - 1 (T+1 开盘买, 持有 3 日开盘卖)。
    expected = opens[4] / opens[1] - 1
    assert labels[0] == pytest.approx(expected, rel=1e-9)
    assert labels[-1] is None
    # 截面 rank 特征落在 [0,1], 缺失中性值 0.5。
    for column in ("__f0", "__f1"):
        values = [v for v in frame[column].to_list() if v is not None]
        assert min(values) >= 0.0 and max(values) <= 1.0
    assert frame["__baseline"].min() >= 0.0


def test_rank_ic_extremes():
    dates = np.array(["d"] * 8, dtype=object)
    prediction = np.arange(8, dtype=np.float64)
    positive = synth.daily_rank_ic(dates, prediction, prediction.copy())
    negative = synth.daily_rank_ic(dates, prediction, prediction[::-1].copy())
    assert positive == [pytest.approx(1.0)]
    assert negative == [pytest.approx(-1.0)]
    assert synth.daily_rank_ic(np.array(["d"] * 3, dtype=object), prediction[:3], prediction[:3]) == []


def test_train_writes_fold_models_and_bundle(tmp_path):
    config = _config()
    bundle = synth.train_synthesis(
        _panel(), config, factor_id="cf_ml_test", label="测试合成",
        version=1, root=synth.synthesis_root(tmp_path),
    )
    assert bundle["model_impl"] == "sklearn.Ridge"
    assert bundle["metrics"]["n_folds"] >= 2
    assert bundle["metrics"]["n_oos_rows"] > 0
    saved = json.loads((synth.synthesis_root(tmp_path) / "cf_ml_test.json").read_text(encoding="utf-8"))
    assert saved["folds"] == bundle["folds"]
    for fold in bundle["folds"]:
        assert (synth.synthesis_root(tmp_path) / fold["model_file"]).exists()
    assert set(bundle["config"]["members"]) == {"fa", "fb"}


def test_materialize_routes_each_fold_and_nulls_outside_oos(tmp_path):
    config = _config()
    panel = _panel()
    bundle = synth.train_synthesis(
        panel, config, factor_id="cf_ml_test", label="测试合成",
        version=1, root=synth.synthesis_root(tmp_path),
    )
    spec = type("Spec", (), {"id": "cf_ml_test", "components": (("fa", 1.0), ("fb", 1.0))})()
    series = synth.materialize_synthesis_factor(panel, spec, data_dir=tmp_path)
    assert series is not None
    assert len(series) == panel.height
    values = series.to_numpy()
    dates = panel["date"].cast(pl.Utf8).to_numpy()
    first_oos = bundle["folds"][0]["oos_start"]
    assert np.isnan(np.asarray(values[dates < first_oos], dtype=np.float64)).all()
    for fold in bundle["folds"]:
        mask = (dates >= fold["oos_start"]) & (dates <= fold["oos_end"])
        assert np.isfinite(np.asarray(values[mask], dtype=np.float64)).all()
    # 每个 fold 独立模型: 不同 OOS 区间的预测分布不应完全相同。
    first = values[(dates >= bundle["folds"][0]["oos_start"]) & (dates <= bundle["folds"][0]["oos_end"])]
    last = values[(dates >= bundle["folds"][-1]["oos_start"]) & (dates <= bundle["folds"][-1]["oos_end"])]
    assert not np.array_equal(first, last)


def test_materialize_is_fail_closed_when_model_missing(tmp_path):
    config = _config()
    panel = _panel()
    bundle = synth.train_synthesis(
        panel, config, factor_id="cf_ml_test", label="测试合成",
        version=1, root=synth.synthesis_root(tmp_path),
    )
    broken = bundle["folds"][0]["model_file"]
    (synth.synthesis_root(tmp_path) / broken).unlink()
    spec = type("Spec", (), {"id": "cf_ml_test", "components": (("fa", 1.0), ("fb", 1.0))})()
    series = synth.materialize_synthesis_factor(panel, spec, data_dir=tmp_path)
    assert series is not None
    dates = panel["date"].cast(pl.Utf8).to_numpy()
    mask = (dates >= bundle["folds"][0]["oos_start"]) & (dates <= bundle["folds"][0]["oos_end"])
    assert np.isnan(np.asarray(series.to_numpy()[mask], dtype=np.float64)).all()


def test_materialize_returns_none_without_bundle_or_columns(tmp_path):
    spec = type("Spec", (), {"id": "cf_ml_absent", "components": (("fa", 1.0), ("fb", 1.0))})()
    assert synth.materialize_synthesis_factor(_panel(days=5), spec, data_dir=tmp_path) is None


def test_to_spec_accepts_synthesis_definition():
    from app.factors.store import to_spec

    definition = {
        "id": "cf_ml_probe",
        "kind": "synthesis",
        "label": "合成探针",
        "members": ["close", "open", "volume"],
        "model": "boosting",
        "status": "draft",
    }
    spec = to_spec(definition)
    assert spec.kind == "synthesis"
    assert spec.inputs == frozenset({"close", "open", "volume"})
    assert "boosting" in spec.formula_text
    with pytest.raises(ValueError, match="未知成员因子"):
        to_spec({**definition, "members": ["close", "uf_does_not_exist"]})
    with pytest.raises(ValueError, match="未知合成模型"):
        to_spec({**definition, "model": "magic"})
    with pytest.raises(ValueError, match="id 必须匹配"):
        to_spec({**definition, "id": "uf_wrong_prefix"})


def test_rank_features_match_between_training_and_inference():
    """缺失与 inf 同时存在时, 训练/推理的截面百分位仍须逐点一致。

    早期物化侧分母只数 is_not_null(), 训练侧数 is_not_null & is_finite(),
    会在有 inf 的交易日产生特征漂移; 两条路径现在共用 _rank_feature_expr。
    """
    dates = _dates(8)
    panel = _panel(days=8, symbols=6).with_columns([
        pl.when((pl.col("symbol") == "600000.SH") & (pl.col("date") == dates[0]))
        .then(None).otherwise(pl.col("fa")).alias("fa"),
        pl.when((pl.col("symbol") == "600001.SH") & (pl.col("date") == dates[0]))
        .then(float("inf")).otherwise(pl.col("fb")).alias("fb"),
    ]).sort(["symbol", "date"])
    config = _config()
    train = synth.build_training_frame(panel, config).sort(["symbol", "date"])
    infer = panel.with_columns([
        synth._rank_feature_expr(pl.col(name), i, "__syn_f")
        for i, name in enumerate(config.members)
    ]).sort(["symbol", "date"])
    for position in range(len(config.members)):
        left = train.select(f"__f{position}").to_numpy().astype(np.float64)
        right = infer.select(f"__syn_f{position}").to_numpy().astype(np.float64)
        np.testing.assert_allclose(left, right, rtol=0, atol=0)
    # 非有限值被当作缺失 → 填中性 0.5; 分母只计有效样本。
    day0 = train.filter(pl.col("date") == dates[0])
    assert day0["__f0"].to_list()[0] == 0.5
    assert day0["__f1"].to_list()[1] == 0.5


def test_bundle_summary_reports_local_model_availability(tmp_path):
    from app.api.factor_synthesis import _bundle_summary

    root = synth.synthesis_root(tmp_path)
    models = root / synth.MODELS_SUBDIR
    models.mkdir(parents=True, exist_ok=True)
    (models / "fold0.joblib").write_bytes(b"stub")
    bundle = {
        "id": "cf_ml_probe", "label": "探针", "model": "ridge",
        "model_impl": "sklearn.Ridge", "members": ["fa", "fb"], "version": 1,
        "created_at": "2026-12-03T00:00:00", "date_range": {}, "metrics": {},
        "folds": [
            {"model_file": f"{synth.MODELS_SUBDIR}/fold0.joblib"},
            {"model_file": f"{synth.MODELS_SUBDIR}/fold1.joblib"},
        ],
    }
    summary = _bundle_summary(bundle, root)
    assert summary["models_total"] == 2
    assert summary["models_available"] == 1


def test_register_factor_version_follows_bundle(monkeypatch, tmp_path):
    """跨机迁移场景: 定义文件已同步但 bundle 重建为 v2, 不得用旧 spec.version+1。"""
    from types import SimpleNamespace

    from app.api import factor_synthesis as api_syn
    from app.factors import registry, store

    captured: dict[str, object] = {}
    original_get_factor = registry.get_factor

    def fake_get_factor(factor_id):
        if factor_id == "cf_ml_probe":
            return SimpleNamespace(kind="synthesis", version=99, inputs=frozenset(), warmup_bars=1)
        return original_get_factor(factor_id)

    monkeypatch.setattr(api_syn, "settings", SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(registry, "get_factor", fake_get_factor)
    monkeypatch.setattr(registry, "register_factor", lambda spec: captured.setdefault("spec", spec))
    monkeypatch.setattr(store, "save_one", lambda _dir, definition: captured.setdefault("definition", definition))
    result = api_syn._register_factor({
        "id": "cf_ml_probe", "label": "探针", "model": "ridge",
        "model_impl": "sklearn.Ridge", "members": ["close", "open"],
        "version": 2, "created_at": "2026-12-03T00:00:00",
        "metrics": {"synthesis": {"ic_mean": 0.01}, "n_folds": 2},
    })
    assert result["version"] == 2
    assert captured["spec"].version == 2  # type: ignore[union-attr]
    assert captured["definition"]["version"] == 2  # type: ignore[index]


def test_delete_run_blocks_when_factor_is_referenced(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api import factor_synthesis as api_syn
    from app.api import factors as factors_api
    from app.factors import registry, store

    monkeypatch.setattr(api_syn, "settings", SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(synth, "settings", SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(factors_api, "_find_references", lambda _dir, _id: ["strategies/demo.json"])
    monkeypatch.setattr(store, "delete_one", lambda _dir, _id: True)
    monkeypatch.setattr(registry, "get_factor", lambda _id: None)
    monkeypatch.setattr(registry, "unregister_factor", lambda _id: None)
    root = synth.synthesis_root()
    synth.save_bundle(root, {
        "id": "cf_ml_ref", "version": 1, "folds": [],
    })
    # 直接调用端点函数时必须显式传 force (Query(False) 对象本身 truthy)。
    with pytest.raises(HTTPException) as blocked:
        api_syn.delete_run("cf_ml_ref", force=False)
    assert blocked.value.status_code == 409
    assert synth.load_bundle(root, "cf_ml_ref") is not None
    result = api_syn.delete_run("cf_ml_ref", force=True)
    assert result["removed_references"] == ["strategies/demo.json"]
    assert synth.load_bundle(root, "cf_ml_ref") is None


def test_api_router_contract():
    from app.api.factor_synthesis import SynthesisRunRequest, router

    paths = {route.path for route in router.routes}
    assert "/api/factor-synthesis/run" in paths
    assert "/api/factor-synthesis/runs/{factor_id}" in paths
    request = SynthesisRunRequest(label="x", members=["fa", "fb"])
    assert request.model == "ridge"
    assert request.holding_days == 5
    with pytest.raises(ValueError):
        SynthesisRunRequest(label="x", members=["only_one"])
