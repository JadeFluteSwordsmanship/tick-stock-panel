"""托管扩展包 macro.cockpit 的解释层 / 模型降级链离线回归。

直接按路径加载 frontend/macro-cockpit/backend 作为包, 不依赖扩展是否已安装。
"""
from __future__ import annotations

import asyncio
import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "frontend" / "macro-cockpit"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

macro_ai = importlib.import_module("backend.macro_ai")
macro_rules = importlib.import_module("backend.macro_rules")
macro_store = importlib.import_module("backend.macro_store")


@pytest.fixture()
def config_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(macro_store, "_DATA_DIR", tmp_path / "macro")
    return tmp_path / "macro"


def _facts():
    return {"scope": "module", "n": "05", "title": "中国宏观", "headline": "x",
            "coverage": "c", "caveat": "k",
            "insights": [{"id": "r:CN_2Y", "label": "中国2Y", "text": "规则文本", "evidence": []},
                         {"id": "spread_crossover", "label": "利差", "text": "规则文本", "evidence": []}],
            "readings": []}


def test_model_chain_defaults_to_fast_fallback(config_dir, monkeypatch):
    from app.services import ai_provider

    monkeypatch.setattr(ai_provider, "current_ai_model", lambda: "hy4")
    monkeypatch.setattr(ai_provider, "current_ai_provider", lambda: "openai_compat")
    assert macro_ai.model_chain() == ["hy4", "hy4-flash"]


def test_model_chain_uses_configured_fallbacks_and_dedups(config_dir, monkeypatch):
    from app.services import ai_provider

    monkeypatch.setattr(ai_provider, "current_ai_model", lambda: "hy4")
    monkeypatch.setattr(ai_provider, "current_ai_provider", lambda: "openai_compat")
    macro_ai.save_ai_config({"fallback_models": "hy4-flash, hy4-flash, fast-b", "timeout_s": 12})
    assert macro_ai.model_chain() == ["hy4", "hy4-flash", "fast-b"]
    assert macro_ai.timeout_s() == 12
    assert (config_dir / "ai_config.json").exists()


def test_save_ai_config_rejects_bad_model_names(config_dir):
    with pytest.raises(ValueError, match="模型名"):
        macro_ai.save_ai_config({"fallback_models": ["bad model; rm -rf"]})
    with pytest.raises(ValueError, match="最多"):
        macro_ai.save_ai_config({"fallback_models": ["a", "b", "c", "d"]})


def test_validate_global_notes_whitelist():
    facts = {"changes": [{"id": "DGS2"}], "notes": [{"id": "spread_crossover"}]}
    out = macro_ai.validate({
        "headline": "总览", "changes": [{"id": "DGS2", "text": "ok"}, {"id": "FAKE", "text": "no"}],
        "notes": [{"id": "spread_crossover", "text": "解释"}, {"id": "NOPE", "text": "no"}],
        "drivers": [{"tag": "growth", "text": "t"}, {"tag": "bad", "text": "t"}],
        "a_share": {"beneficiaries": ["b"], "pressured": [], "pricing": []}, "risk": "r",
    }, facts)
    assert [x["id"] for x in out["changes"]] == ["DGS2"]
    assert [x["id"] for x in out["notes"]] == ["spread_crossover"]
    assert [x["tag"] for x in out["drivers"]] == ["growth"]


def test_validate_module_whitelist():
    out = macro_ai.validate_module({"headline": "h", "insights": [
        {"id": "spread_crossover", "text": "ok"}, {"id": "invented", "text": "no"}], "caveat": "c"}, _facts())
    assert [x["id"] for x in out["insights"]] == ["spread_crossover"]


def test_call_chain_falls_back_to_flash_on_timeout(config_dir, monkeypatch):
    from app.services import ai_provider

    monkeypatch.setattr(ai_provider, "ai_configured", lambda p: True)
    monkeypatch.setattr(ai_provider, "current_ai_provider", lambda: "openai_compat")
    monkeypatch.setattr(ai_provider, "current_ai_model", lambda: "hy4")
    seen: list[str] = []

    async def fake_generate(messages, *, temperature, max_tokens, timeout, model=None, reasoning_effort=None):
        seen.append(model or "default")
        if model == "hy4":
            raise TimeoutError("Hy4 timed out")
        return json.dumps({"headline": "模块解读", "insights": [
            {"id": "spread_crossover", "text": "短端政策预期分化主导"}], "caveat": "口径"})

    monkeypatch.setattr(macro_ai, "_host_generate", lambda: fake_generate)
    facts = _facts()
    payload, attempts, used = asyncio.run(macro_ai._call_chain(facts, macro_ai._messages(facts)))
    assert seen == ["hy4", "hy4-flash"]
    assert used == "hy4-flash"
    assert [a["ok"] for a in attempts] == [False, True]
    assert payload["insights"][0]["id"] == "spread_crossover"
    assert macro_ai.reasoning_effort() == "none"


def test_generate_caches_per_module_scope(config_dir, monkeypatch):
    from app.services import ai_provider

    monkeypatch.setattr(ai_provider, "ai_configured", lambda p: True)
    monkeypatch.setattr(ai_provider, "current_ai_provider", lambda: "openai_compat")
    monkeypatch.setattr(ai_provider, "current_ai_model", lambda: "hy4-flash")

    calls = []

    async def fake_generate(messages, *, temperature, max_tokens, timeout, model=None, reasoning_effort=None):
        calls.append(model)
        return json.dumps({"headline": "模块解读", "insights": [
            {"id": "r:CN_2Y", "text": "解释"}], "caveat": "口径"})

    monkeypatch.setattr(macro_ai, "_host_generate", lambda: fake_generate)
    facts = _facts()
    first = asyncio.run(macro_ai.generate(facts))
    second = asyncio.run(macro_ai.generate(facts))
    assert first["ai_generated"] and first["model"] == "hy4-flash"
    assert second["cached"] is True and len(calls) == 1
    cache = json.loads((config_dir / "explanation.json").read_text("utf-8"))
    assert "module:05" in cache


def test_module_facts_include_structural_notes():
    snap = {"as_of": "2026-12-07", "series": {
        "USCN2_SPREAD": {"label": "中美 2Y 利差", "unit": "pct", "freq": "daily", "change_kind": "diff_bp",
                         "delta": 5.66, "delta_label": "近20个交易日", "last": 3.61, "last_date": "2026-12-04",
                         "stale": False, "points": [[f"d{i:03d}", 2.06 + i * 0.013] for i in range(118)]},
        "USCN10_SPREAD": {"label": "中美 10Y 利差", "unit": "pct", "freq": "daily", "change_kind": "diff_bp",
                          "delta": -8.35, "delta_label": "近20个交易日", "last": 3.44, "last_date": "2026-12-04",
                          "stale": False, "points": [[f"d{i:03d}", 2.29 + i * 0.01] for i in range(118)]},
        "USDCNH": {"label": "USD/CNH", "unit": "fx", "freq": "daily", "change_kind": "pct_change",
                   "delta": -0.04, "delta_label": "近20个交易日", "last": 6.66, "last_date": "2026-12-07",
                   "stale": False, "points": []},
        "DXY": {"label": "美元指数", "unit": "index", "freq": "daily", "change_kind": "pct_change",
                "delta": 2.94, "delta_label": "近20个交易日", "last": 104.65, "last_date": "2026-12-07",
                "stale": False, "points": []},
    }}
    module = {"n": "05", "title": "中国宏观与A股映射",
              "charts": [{"ids": ["USCN2_SPREAD", "USCN10_SPREAD"]}],
              "tables": [{"ids": ["USDCNH", "DXY"]}]}
    mf = macro_rules.build_module_facts(snap, module)
    ids = {i["id"] for i in mf["insights"]}
    assert "spread_crossover" in ids and "cny_export" in ids
    cross = next(i for i in mf["insights"] if i["id"] == "spread_crossover")
    assert "隐含假设" not in cross["text"] and "隐含假设" in cross["assumption"]
    gf = macro_rules.build_facts(snap)
    assert "出口链" in "、".join(gf["a_share"]["pressured"])
    assert not any("出口链" in b for b in gf["a_share"]["beneficiaries"])
