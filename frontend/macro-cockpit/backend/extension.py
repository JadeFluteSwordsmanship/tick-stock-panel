"""全球宏观驾驶舱 — 托管扩展包入口。

所有接口位于 /api/extensions/macro.cockpit/, 通过 registrar 注册,
不进入主仓路由表, 也不声明任何核心 Provider dataset。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException
from app.extensions import BACKEND_EXTENSION_API_VERSION

from . import macro_ai, macro_rules, macro_store

EXTENSION_ID = "macro.cockpit"
EXTENSION_API_VERSION = BACKEND_EXTENSION_API_VERSION
VERSION = "1.2.1"

# 模块 01 由页面自身按 4 组图表渲染（不进后端 MODULES 清单），
# 这里镜像同一清单供模块级规则解读取数，避免前后端事实来源不一致。
MODULE_01: dict[str, Any] = {
    "n": "01", "title": "美国货币政策与利率",
    "charts": [
        {"ids": ["DGS2", "DGS10", "DGS30"]},
        {"ids": ["REAL5YEAR", "REAL7YEAR", "REAL10YEAR", "REAL20YEAR", "REAL30YEAR"]},
        {"ids": ["T5YIE", "T10YIE", "T5YIFR"]},
        {"ids": ["DFEDTARU", "DFEDTARL", "EFFR", "ZQ_IMPLIED", "DGS2"]},
    ],
    "tables": [{"ids": ["DGS2", "DGS10", "DGS30", "T10Y2Y", "EFFR", "DFEDTARU",
                        "DFEDTARL", "ZQ_IMPLIED", "T5YIE", "T10YIE", "T5YIFR",
                        "REAL10YEAR", "DFII10"]}],
}


def _module_spec(snap: dict[str, Any], n: str) -> dict[str, Any] | None:
    if n == "01":
        return MODULE_01
    return next((m for m in snap.get("modules") or [] if str(m.get("n")) == n), None)


def setup(registrar) -> None:
    router = APIRouter(prefix=f"/api/extensions/{EXTENSION_ID}")

    @router.get("/status")
    def status() -> dict[str, Any]:
        cfg = macro_ai.ai_config()
        return {"ready": macro_store._DATA_DIR is not None, "id": EXTENSION_ID,
                "version": VERSION, "cache_age_s": macro_store.cache_age(),
                "cache_ttl_s": macro_store.CACHE_TTL,
                "refreshing": macro_store.refresh_status(),
                "ai_chain": cfg.get("chain") or [], "ai_timeout_s": cfg.get("timeout_s")}

    @router.get("/snapshot")
    def snapshot() -> dict[str, Any]:
        return _compose(macro_store.load_snapshot())

    @router.post("/refresh")
    def refresh() -> dict[str, Any]:
        return _compose(macro_store.load_snapshot(force=True))

    @router.get("/ai-config")
    def ai_config() -> dict[str, Any]:
        return macro_ai.ai_config()

    @router.post("/ai-config")
    def save_ai_config(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        try:
            return macro_ai.save_ai_config(body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/explain")
    async def explain(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        snap = macro_store.load_snapshot()
        force = bool(body.get("force"))
        if body.get("scope") == "module":
            n = str(body.get("n") or "")
            spec = _module_spec(snap, n)
            if spec is None:
                raise HTTPException(status_code=404, detail=f"未知模块 {n}")
            facts = macro_rules.build_module_facts(snap, spec)
        else:
            facts = macro_rules.build_facts(snap)
        return await macro_ai.generate(facts, force=force)

    registrar.include_router(router)


def _compose(snap: dict[str, Any]) -> dict[str, Any]:
    facts = macro_rules.build_facts(snap)
    status = {**(snap.get("status") or {}), "refreshing": macro_store.refresh_status()}
    # 已落盘的模块级 AI 解读随快照一起返回，切页不必为 6 个模块各发一次请求
    ai_modules: dict[str, Any] = {}
    module_facts: dict[str, Any] = {}
    specs: list[dict[str, Any]] = [MODULE_01, *(snap.get("modules") or [])]
    for spec in specs:
        mf = macro_rules.build_module_facts(snap, spec)
        n = str(spec.get("n"))
        module_facts[n] = mf
        payload = macro_ai.cached_for(mf)
        if payload:
            meta = macro_ai.cached_meta(mf) or {}
            ai_modules[n] = {
                "payload": payload, "model": meta.get("model", ""),
                "generated_at": meta.get("generated_at", ""),
            }
    return {**snap, "status": status, "rules": facts, "ai": macro_ai.cached_for(facts),
            "module_facts": module_facts, "ai_modules": ai_modules}


def startup(context) -> None:
    macro_store.configure(context.data_dir)
