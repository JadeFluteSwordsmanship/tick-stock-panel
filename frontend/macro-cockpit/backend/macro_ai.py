"""AI 结构化 JSON harness — 复用宿主 custom_signals_ai 的范式。

规则层先产出 facts; AI 只在固定 schema 内做组织与措辞, 不得产生新数值、
新日期或投资建议。输出经白名单校验后落盘缓存, 失败降级为纯规则文案。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from typing import Any

from . import macro_store

SYSTEM = """你是宏观研究助理。用户会给你一段由规则引擎生成的 JSON facts（含指标变化、驱动标签、A股映射、coverage 数据覆盖说明）。
请把它组织成一段可核验的中文解读，严格返回如下 JSON 对象，不要输出 Markdown、代码围栏或解释文字：
{
  "headline": "不超过 90 字的一句话总览",
  "changes": [{"id": "facts.changes 里的指标 id", "text": "不超过 60 字，说明这个变化意味着什么"}],
  "drivers": [{"tag": "growth|inflation|monetary|credit|safehaven", "text": "不超过 70 字"}],
  "a_share": {"beneficiaries": ["不超过 24 字"], "pressured": ["不超过 24 字"], "pricing": ["不超过 60 字"]},
  "risk": "不超过 80 字的风险提示"
}
硬性约束：
1. 只能引用 facts 中出现的数值、日期与指标 id；不得新增任何数字或预测数值。
2. changes 最多 6 条，drivers 最多 5 条，每个数组最多 6 项。
3. 不得给出买卖建议、目标价或收益承诺；措辞用「可能」「倾向于」等概率表述。
4. 不得宣称 facts.coverage 中列为「未接入」的指标已有数据，不得把不同频率指标混为同一时间口径。
5. 所有文本使用简体中文。
"""

_TAGS = {"growth", "inflation", "monetary", "credit", "safehaven"}
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def _extract(text: str) -> dict | None:
    if not text:
        return None
    m = _FENCE.search(text)
    raw = m.group(1) if m else text
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(raw[start:end + 1])
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def _clip(v: Any, n: int) -> str:
    return str(v).strip()[:n] if isinstance(v, str) else ""


def _strings(v: Any, n: int, limit: int = 6) -> list[str]:
    if not isinstance(v, list):
        return []
    return [s for s in (_clip(x, n) for x in v[:limit]) if s]


def validate(payload: Any, facts: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("AI 返回的 JSON 不是对象")
    allowed = {c["id"] for c in facts.get("changes", [])}
    changes = []
    for item in payload.get("changes") or []:
        if not isinstance(item, dict) or item.get("id") not in allowed:
            continue
        text = _clip(item.get("text"), 60)
        if text:
            changes.append({"id": item["id"], "text": text})
    drivers = []
    for item in payload.get("drivers") or []:
        if not isinstance(item, dict) or item.get("tag") not in _TAGS:
            continue
        text = _clip(item.get("text"), 70)
        if text:
            drivers.append({"tag": item["tag"], "text": text})
    raw_share = payload.get("a_share") if isinstance(payload.get("a_share"), dict) else {}
    return {
        "headline": _clip(payload.get("headline"), 90),
        "changes": changes[:6], "drivers": drivers[:5],
        "a_share": {
            "beneficiaries": _strings(raw_share.get("beneficiaries"), 24),
            "pressured": _strings(raw_share.get("pressured"), 24),
            "pricing": _strings(raw_share.get("pricing"), 60),
        },
        "risk": _clip(payload.get("risk"), 80),
    }


def _hash(facts: dict) -> str:
    return hashlib.sha256(json.dumps(facts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _cached() -> dict | None:
    p = macro_store.explanation_path()
    if not p or not p.exists():
        return None
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _save(data: dict) -> None:
    p = macro_store.explanation_path()
    if not p:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    tmp.replace(p)


def cached_for(facts: dict) -> dict | None:
    c = _cached()
    if c and c.get("hash") == _hash(facts) and c.get("payload"):
        return c["payload"]
    return None


async def generate(facts: dict, force: bool = False) -> dict:
    """返回 {ai_generated, payload?, facts, error?}。失败时 facts 可直接用于规则降级。"""
    if not force:
        hit = cached_for(facts)
        if hit:
            return {"ai_generated": True, "payload": hit, "facts": facts, "cached": True}
    try:
        from app.services.ai_provider import ai_configured, current_ai_model, current_ai_provider, generate_ai_text
        provider = current_ai_provider()
        if not ai_configured(provider):
            return {"ai_generated": False, "facts": facts, "error": "AI 未配置，已使用规则解读"}
        messages = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(facts, ensure_ascii=False, separators=(",", ":"))},
        ]
        text = await generate_ai_text(messages, temperature=0.2, max_tokens=None)
        payload = validate(_extract(text), facts)
        if not payload["headline"]:
            raise ValueError("AI 未返回 headline")
    except Exception as exc:
        return {"ai_generated": False, "facts": facts,
                "error": f"AI 解读不可用，已使用规则解读：{type(exc).__name__}: {str(exc)[:120]}"}
    meta = {"hash": _hash(facts), "payload": payload,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "provider": str(provider), "model": str(current_ai_model() or "")}
    _save(meta)
    return {"ai_generated": True, "payload": payload, "facts": facts,
            "generated_at": meta["generated_at"], "model": meta["model"], "cached": False}
