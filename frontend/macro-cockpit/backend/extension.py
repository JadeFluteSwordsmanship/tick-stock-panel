"""全球宏观驾驶舱 — 托管扩展包入口。

所有接口位于 /api/extensions/macro.cockpit/, 通过 registrar 注册,
不进入主仓路由表, 也不声明任何核心 Provider dataset。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body
from app.extensions import BACKEND_EXTENSION_API_VERSION

from . import macro_ai, macro_rules, macro_store

EXTENSION_ID = "macro.cockpit"
EXTENSION_API_VERSION = BACKEND_EXTENSION_API_VERSION


def setup(registrar) -> None:
    router = APIRouter(prefix=f"/api/extensions/{EXTENSION_ID}")

    @router.get("/status")
    def status() -> dict[str, Any]:
        return {"ready": macro_store._DATA_DIR is not None, "id": EXTENSION_ID,
                "version": "1.1.3", "cache_age_s": macro_store.cache_age(),
                "cache_ttl_s": macro_store.CACHE_TTL,
                "refreshing": macro_store.refresh_status()}

    @router.get("/snapshot")
    def snapshot() -> dict[str, Any]:
        return _compose(macro_store.load_snapshot())

    @router.post("/refresh")
    def refresh() -> dict[str, Any]:
        return _compose(macro_store.load_snapshot(force=True))

    @router.post("/explain")
    async def explain(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        snap = macro_store.load_snapshot()
        facts = macro_rules.build_facts(snap)
        return await macro_ai.generate(facts, force=bool(body.get("force")))

    registrar.include_router(router)


def _compose(snap: dict[str, Any]) -> dict[str, Any]:
    facts = macro_rules.build_facts(snap)
    status = {**(snap.get("status") or {}), "refreshing": macro_store.refresh_status()}
    return {**snap, "status": status, "rules": facts, "ai": macro_ai.cached_for(facts)}


def startup(context) -> None:
    macro_store.configure(context.data_dir)
