"""AI 结构化 JSON harness — 复用宿主 AI, 主模型超时自动切备用模型。

规则层先产出 facts（全局或模块级）; AI 只在固定 schema 内做组织与措辞,
不得产生新数值、新日期或投资建议。输出经白名单校验后落盘缓存, 失败降级
为纯规则文案。模型链只覆盖单次请求的 model 参数, 不改宿主全局配置。
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import re
import threading
import time
from datetime import datetime
from typing import Any

from . import macro_store

SYSTEM = """你是宏观研究助理。用户会给你一段由规则引擎生成的 JSON facts（含指标变化、驱动标签、A股映射、coverage 数据覆盖说明、notes 结构性观察）。
请把它组织成一段可核验的中文解读，严格返回如下 JSON 对象，不要输出 Markdown、代码围栏或解释文字：
{
  "headline": "不超过 90 字的一句话总览",
  "changes": [{"id": "facts.changes 里的指标 id", "text": "不超过 60 字，说明这个变化意味着什么"}],
  "drivers": [{"tag": "growth|inflation|monetary|credit|safehaven", "text": "不超过 70 字"}],
  "a_share": {"beneficiaries": ["不超过 24 字"], "pressured": ["不超过 24 字"], "pricing": ["不超过 60 字"]},
  "notes": [{"id": "facts.notes 里的 id", "text": "不超过 90 字，解释这条结构性观察的隐含假设或归因边界"}],
  "risk": "不超过 80 字的风险提示"
}
硬性约束：
1. 只能引用 facts 中出现的数值、日期与指标 id；不得新增任何数字或预测数值。
2. changes 最多 6 条，drivers 最多 5 条，notes 最多 4 条，每个数组最多 6 项。
3. 不得给出买卖建议、目标价或收益承诺；措辞用「可能」「倾向于」等概率表述，不得把相关性说成因果。
4. 不得宣称 facts.coverage 中列为「未接入」的指标已有数据，不得把不同频率指标混为同一时间口径。
5. 解释 notes 时须区分「短端政策利率预期」与「长端增长/通胀/期限溢价预期」；人民币升值不得表述为利好出口链。
6. 所有文本使用简体中文。
"""

MODULE_SYSTEM = """你是宏观研究助理。用户会给你某个模块的规则引擎 JSON facts（scope=module，含 headline、insights 结构性观察、readings 读数、coverage、caveat）。
请把它组织成一段可核验的中文解读，严格返回如下 JSON 对象，不要输出 Markdown、代码围栏或解释文字：
{
  "headline": "不超过 90 字的一句话总览",
  "insights": [{"id": "facts.insights 里的 id", "text": "不超过 90 字，说明这条观察的驱动或隐含假设"}],
  "caveat": "不超过 80 字的口径或风险提示"
}
硬性约束：
1. insights 的 id 只能取自 facts.insights，最多 8 条；只能引用 facts 中出现的数值、日期与 id，不得新增任何数字。
2. 不得把相关性说成因果，不得给出买卖建议、目标价或收益承诺。
3. 不得宣称 facts.coverage 中列为「未接入」的指标已有数据，不得把不同频率指标混为同一时间口径。
4. 短端利差与长端利差的含义要区分；人民币升值不得表述为利好出口链。
5. 所有文本使用简体中文。
"""

_TAGS = {"growth", "inflation", "monetary", "credit", "safehaven"}
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)

DEFAULT_TIMEOUT = 25.0
MIN_TIMEOUT = 10.0
MAX_TIMEOUT = 60.0
MAX_FALLBACKS = 3
# 结构化解读正文很短，限制输出 token 可显著缩短慢模型的首包/生成耗时
_OUTPUT_TOKENS = 1600
# Hy4 / Hy4-flash 是推理模型: 不关思考时 1600 token 会全部消耗在 reasoning_tokens
# 上而正文为空, 放开上限又要约 90s。结构化 harness 用 reasoning_effort=none。
_EFFORTS = {"none", "minimal", "low", "medium", "high", ""}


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


def _keyed(v: Any, allowed: set[str], n: int, limit: int) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not isinstance(v, list):
        return out
    for item in v:
        if not isinstance(item, dict) or item.get("id") not in allowed:
            continue
        text = _clip(item.get("text"), n)
        if text:
            out.append({"id": item["id"], "text": text})
    return out[:limit]


def validate(payload: Any, facts: dict) -> dict:
    """全局解读白名单校验：id 必须来自 facts.changes / facts.notes。"""
    if not isinstance(payload, dict):
        raise ValueError("AI 返回的 JSON 不是对象")
    allowed = {c["id"] for c in facts.get("changes", [])}
    notes = {n["id"] for n in facts.get("notes", [])}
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
        "changes": _keyed(payload.get("changes"), allowed, 60, 6),
        "drivers": drivers[:5],
        "a_share": {
            "beneficiaries": _strings(raw_share.get("beneficiaries"), 24),
            "pressured": _strings(raw_share.get("pressured"), 24),
            "pricing": _strings(raw_share.get("pricing"), 60),
        },
        "notes": _keyed(payload.get("notes"), notes, 90, 4),
        "risk": _clip(payload.get("risk"), 80),
    }


def validate_module(payload: Any, facts: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("AI 返回的 JSON 不是对象")
    allowed = {c["id"] for c in facts.get("insights", [])}
    return {
        "headline": _clip(payload.get("headline"), 90),
        "insights": _keyed(payload.get("insights"), allowed, 90, 8),
        "caveat": _clip(payload.get("caveat"), 80),
    }


# ---------------------------------------------------------------- 配置与模型链
def _config_file() -> dict:
    p = macro_store.ai_config_path()
    if not p or not p.exists():
        return {}
    try:
        data = json.loads(p.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_config(data: dict) -> None:
    p = macro_store.ai_config_path()
    if not p:
        raise RuntimeError("扩展数据目录未就绪")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(p)


def _secret_fallbacks() -> list[str]:
    """可选：在 data/user_data/secrets.json 里用 ai_fallback_models 统一配置。"""
    try:
        from app import secrets_store

        raw = secrets_store.load().get("ai_fallback_models")
    except Exception:
        return []
    if isinstance(raw, str):
        raw = [x.strip() for x in raw.split(",")]
    if not isinstance(raw, list):
        return []
    return [str(x).strip() for x in raw if str(x).strip()][:MAX_FALLBACKS]


def _auto_fallbacks(primary: str) -> list[str]:
    key = primary.lower()
    if "hy4" in key and "flash" not in key:
        return ["hy4-flash"]
    if "hunyuan" in key and "flash" not in key:
        return ["hunyuan-flash"]
    return []


def model_chain() -> list[str]:
    """主模型 → 备用模型（去重、限量）。Codex CLI 不支持单请求换模型。"""
    try:
        from app.services.ai_provider import CODEX_CLI_PROVIDER, current_ai_model, current_ai_provider

        primary = str(current_ai_model() or "").strip()
        provider = current_ai_provider()
    except Exception:
        return []
    if not primary or provider == CODEX_CLI_PROVIDER:
        return [primary] if primary else []
    cfg = _config_file()
    raw = cfg.get("fallback_models")
    fallbacks = [str(x).strip() for x in raw if str(x).strip()] if isinstance(raw, list) else []
    if not fallbacks:
        fallbacks = _secret_fallbacks() or _auto_fallbacks(primary)
    out: list[str] = []
    for m in [primary, *fallbacks]:
        if m and m not in out:
            out.append(m)
    return out[:1 + MAX_FALLBACKS]


def timeout_s() -> float:
    try:
        v = float(_config_file().get("timeout_s", DEFAULT_TIMEOUT))
        return min(MAX_TIMEOUT, max(MIN_TIMEOUT, v))
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT


def reasoning_effort() -> str:
    v = str(_config_file().get("reasoning_effort", "none") or "").strip().lower()
    return v if v in _EFFORTS else "none"


def ai_config() -> dict:
    """供页面「AI 解读配置」栏目展示：当前接入、模型链、配置方法与落盘位置。"""
    info: dict[str, Any] = {"provider": "", "protocol": "", "base_url": "", "configured": False,
                            "primary_model": "", "fallback_models": [], "chain": model_chain(),
                            "timeout_s": timeout_s(), "reasoning_effort": reasoning_effort(),
                            "supports_model_override": False,
                            "config_path": str(macro_store.ai_config_path() or ""), "secrets_path": ""}
    try:
        from app import secrets_store
        from app.services.ai_provider import (
            ai_configured, current_ai_model, current_ai_protocol, current_ai_provider,
            generate_ai_text,
        )

        provider = current_ai_provider()
        info.update({
            "provider": provider, "protocol": current_ai_protocol(),
            "base_url": str(secrets_store.get_ai_config("ai_base_url", "")),
            "configured": ai_configured(provider), "primary_model": str(current_ai_model() or ""),
            "secrets_path": str(secrets_store.file_path()),
            "supports_model_override": "model" in inspect.signature(generate_ai_text).parameters,
        })
    except Exception as exc:
        info["error"] = f"读取宿主 AI 配置失败：{type(exc).__name__}"
    cfg = _config_file()
    info["fallback_models"] = [m for m in (cfg.get("fallback_models") or []) if isinstance(m, str)]
    info["howto"] = [
        "主模型在「设置 → AI 接入」里选择并保存，写入 data/user_data/secrets.json 的 ai_model；改主模型会影响项目所有 AI 功能。",
        "备用模型在本栏目按优先级填写（逗号分隔），只作用于宏观解读；Hy4 超时后会自动改试 Hy4-flash。",
        "也可在 data/user_data/secrets.json 增加 ai_fallback_models（数组或逗号串）作为全局备用模型链。",
        "Hy4 / Hy4-flash 是推理模型：解读请求用 reasoning_effort=none 关闭思考，否则输出预算全部被 reasoning_tokens 吃掉、正文为空并触发 150s 超时。",
        "本栏目配置落盘在 data/macro/ai_config.json；单模型超时、推理档与解读结果缓存都在 data/macro/ 下，不进核心 Provider dataset。",
    ]
    return info


def save_ai_config(payload: dict) -> dict:
    """只写扩展自身配置；可选 primary_model 写入宿主 secrets.json（显式改动全局主模型）。"""
    cfg = _config_file()
    if "fallback_models" in payload:
        raw = payload["fallback_models"]
        if isinstance(raw, str):
            raw = [x.strip() for x in raw.split(",")]
        if not isinstance(raw, list) or len(raw) > MAX_FALLBACKS:
            raise ValueError(f"备用模型最多 {MAX_FALLBACKS} 个")
        cleaned = []
        for item in raw:
            m = str(item).strip()
            if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,64}", m or ""):
                raise ValueError("模型名只支持字母数字与 . _ : / -，长度 ≤64")
            if m not in cleaned:
                cleaned.append(m)
        cfg["fallback_models"] = cleaned
    if "timeout_s" in payload:
        try:
            v = float(payload["timeout_s"])
        except (TypeError, ValueError) as exc:
            raise ValueError("单模型超时须为数字") from exc
        cfg["timeout_s"] = min(MAX_TIMEOUT, max(MIN_TIMEOUT, v))
    if "reasoning_effort" in payload:
        v = str(payload["reasoning_effort"] or "").strip().lower()
        if v not in _EFFORTS:
            raise ValueError("推理档只支持 none / minimal / low / medium / high")
        cfg["reasoning_effort"] = v
    if payload.get("primary_model") is not None:
        m = str(payload["primary_model"]).strip()
        if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,64}", m or ""):
            raise ValueError("主模型名非法")
        from app import secrets_store

        secrets_store.save({"ai_model": m})
    _write_config(cfg)
    return ai_config()


# ---------------------------------------------------------------- 缓存
def _hash(facts: dict) -> str:
    return hashlib.sha256(json.dumps(facts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def scope_of(facts: dict) -> str:
    return f"module:{facts.get('n')}" if facts.get("scope") == "module" else "global"


def _cached() -> dict:
    p = macro_store.explanation_path()
    if not p or not p.exists():
        return {}
    try:
        data = json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict) and "hash" in data and "payload" in data:
        return {"global": data}  # 兼容 1.1.x 单份缓存
    return data if isinstance(data, dict) else {}


_CACHE_LOCK = threading.Lock()


def _save(scope: str, meta: dict) -> None:
    p = macro_store.explanation_path()
    if not p:
        return
    with _CACHE_LOCK:
        cache = _cached()
        cache[scope] = meta
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False), "utf-8")
        tmp.replace(p)


import threading  # noqa: E402  (置于缓存函数后, 保持代码块可读)

def cached_for(facts: dict) -> dict | None:
    meta = _cached().get(scope_of(facts))
    if meta and meta.get("hash") == _hash(facts) and meta.get("payload"):
        return meta["payload"]
    return None


def cached_meta(facts: dict) -> dict | None:
    meta = _cached().get(scope_of(facts))
    return meta if meta and meta.get("hash") == _hash(facts) else None


# ---------------------------------------------------------------- 生成
def _messages(facts: dict) -> list[dict[str, str]]:
    module = facts.get("scope") == "module"
    return [{"role": "system", "content": MODULE_SYSTEM if module else SYSTEM},
            {"role": "user", "content": json.dumps(facts, ensure_ascii=False, separators=(",", ":"))}]


def _host_generate():
    from app.services.ai_provider import generate_ai_text

    return generate_ai_text


async def _call_chain(facts: dict, messages: list[dict[str, str]]) -> tuple[dict, list[dict], str]:
    """按模型链逐个尝试；每个模型都有硬超时，超时/报错/JSON 不合规都切下一个。"""
    from app.services.ai_provider import ai_configured, current_ai_provider

    provider = current_ai_provider()
    if not ai_configured(provider):
        raise RuntimeError("AI 未配置，请在「设置 → AI 接入」配置 API Key 与主模型")
    generate = _host_generate()
    params = inspect.signature(generate).parameters
    supports_override = "model" in params
    chain = model_chain() if supports_override else model_chain()[:1]
    if not chain:
        raise RuntimeError("AI 主模型为空，请在「设置 → AI 接入」选择模型")
    limit, attempts = timeout_s(), []
    validator = validate_module if facts.get("scope") == "module" else validate
    for model in chain:
        started = time.monotonic()
        try:
            kwargs: dict[str, Any] = {"temperature": 0.2, "max_tokens": _OUTPUT_TOKENS,
                                      "timeout": limit}
            if supports_override:
                kwargs["model"] = model
            if "reasoning_effort" in params:
                kwargs["reasoning_effort"] = reasoning_effort()
            text = await asyncio.wait_for(generate(messages, **kwargs), timeout=limit + 2)
            payload = validator(_extract(text), facts)
            if not payload.get("headline"):
                raise ValueError("AI 未返回 headline")
            attempts.append({"model": model, "ok": True, "elapsed_s": round(time.monotonic() - started, 1)})
            return payload, attempts, model
        except Exception as exc:  # noqa: BLE001 — 降级链须吞掉任一模型的失败
            attempts.append({"model": model, "ok": False, "elapsed_s": round(time.monotonic() - started, 1),
                             "error": f"{type(exc).__name__}: {str(exc)[:100]}"})
    raise RuntimeError("；".join(f"{a['model']} {a.get('error', '')}" for a in attempts) or "AI 调用失败")


async def generate(facts: dict, force: bool = False) -> dict:
    """返回 {ai_generated, payload?, facts, error?, attempts, model?, cached?}。

    失败时 facts 可直接用于规则降级；attempts 让页面看到「Hy4 超时 → Hy4-flash」。
    """
    if not force:
        hit = cached_for(facts)
        if hit:
            meta = cached_meta(facts) or {}
            return {"ai_generated": True, "payload": hit, "facts": facts, "cached": True,
                    "attempts": meta.get("attempts") or [], "model": meta.get("model", "")}
    try:
        payload, attempts, model = await _call_chain(facts, _messages(facts))
    except Exception as exc:
        return {"ai_generated": False, "facts": facts, "attempts": [],
                "error": f"AI 解读不可用，已使用规则解读：{type(exc).__name__}: {str(exc)[:180]}"}
    meta = {"hash": _hash(facts), "payload": payload,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "provider": str(ai_config().get("provider") or ""), "model": model,
            "attempts": attempts}
    _save(scope_of(facts), meta)
    return {"ai_generated": True, "payload": payload, "facts": facts,
            "generated_at": meta["generated_at"], "model": model, "attempts": attempts,
            "cached": False}
