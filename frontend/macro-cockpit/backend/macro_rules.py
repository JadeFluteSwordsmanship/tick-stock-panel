"""规则解释层: 变化雷达 → 驱动归因 → A股映射。

只使用已落盘且核验过发布日期的序列, 不产生任何新数值; AI 只在这些 facts
上做组织与措辞。五个驱动标签对齐用户口径: 经济增长 / 通胀 / 货币政策 /
财政信用 / 避险需求。
"""
from __future__ import annotations

import math
import statistics
from typing import Any

DRIVER_LABELS = {
    "growth": "经济增长",
    "inflation": "通胀",
    "monetary": "货币政策",
    "credit": "财政信用",
    "safehaven": "避险需求",
}

DRIVER_OF = {
    "DGS2": "monetary", "EFFR": "monetary", "DFEDTARU": "monetary", "DFEDTARL": "monetary",
    "ZQ_IMPLIED": "monetary", "DFII10": "monetary", "REAL5YEAR": "monetary", "REAL7YEAR": "monetary",
    "REAL10YEAR": "monetary", "T10Y2Y": "growth", "DGS10": "growth", "DGS30": "credit",
    "REAL20YEAR": "credit", "REAL30YEAR": "credit", "T5YIE": "inflation",
    "T10YIE": "inflation", "T5YIFR": "inflation", "DXY": "safehaven",
    "XAUUSD": "safehaven", "GOLD_FUT": "safehaven",
}

WATCH = ["DXY", "REAL10YEAR", "DGS2", "DGS10", "DGS30", "T5YIE",
         "T10YIE", "T5YIFR", "EFFR", "ZQ_IMPLIED", "T10Y2Y", "GOLD_FUT"]

_LOOKBACK = {"daily": 20, "weekly": 4, "monthly": 3}


def _zscore(series: dict[str, Any]) -> float | None:
    pts = series.get("points") or []
    n = _LOOKBACK.get(series.get("freq"), 20)
    if len(pts) < n + 12:
        return None
    vals = [p[1] for p in pts]
    deltas = []
    for i in range(n, len(vals)):
        base = vals[i - n]
        if series.get("change_kind") == "diff_bp":
            deltas.append((vals[i] - base) * 100)
        elif series.get("change_kind") == "pct_change":
            deltas.append((vals[i] / base - 1) * 100 if base else 0)
        else:
            deltas.append(vals[i] - base)
    if len(deltas) < 12:
        return None
    sd = statistics.pstdev(deltas[:-1])
    if not math.isfinite(sd) or sd < 1e-9:
        return None
    return (deltas[-1] - statistics.mean(deltas[:-1])) / sd


def _delta_text(s: dict[str, Any]) -> str:
    d = s.get("delta")
    if d is None:
        return "数据不足"
    if s.get("change_kind") == "diff_bp":
        return f"{'+' if d >= 0 else ''}{d:.0f}bp"
    if s.get("change_kind") == "pct_change":
        return f"{'+' if d >= 0 else ''}{d:.2f}%"
    return f"{'+' if d >= 0 else ''}{d:.2f}"


def _direction(s: dict[str, Any]) -> str:
    d = s.get("delta")
    if d is None or abs(d) < 1e-9:
        return "基本持平"
    return "上行" if d > 0 else "回落"


def build_facts(snap: dict[str, Any]) -> dict[str, Any]:
    series = snap.get("series") or {}
    changes: list[dict[str, Any]] = []
    for sid in WATCH:
        s = series.get(sid)
        if not s or s.get("last") is None or s.get("delta") is None:
            continue
        z = _zscore(s)
        changes.append({
            "id": sid, "label": s["label"], "value": s["last"],
            "direction": _direction(s), "delta": s["delta"],
            "delta_text": _delta_text(s), "window": s["delta_label"],
            "z": round(z, 2) if z is not None and math.isfinite(z) else None,
            "driver": DRIVER_OF.get(sid, "growth"),
            "as_of": s["last_date"], "stale": bool(s.get("stale")),
            "source": s.get("source"),
        })
    changes.sort(key=lambda c: (abs(c["z"]) if c["z"] is not None else 0, abs(c["delta"])), reverse=True)
    top = changes[:6]

    drivers: list[dict[str, Any]] = []
    for tag, label in DRIVER_LABELS.items():
        ev = [c for c in changes if c["driver"] == tag and c["direction"] != "基本持平"]
        if not ev:
            drivers.append({"tag": tag, "label": label, "summary": "本期无可核验变化", "evidence": []})
            continue
        up = sum(1 for c in ev if c["direction"] == "上行")
        down = len(ev) - up
        tone = "整体上行" if up > down else "整体回落" if down > up else "方向分化"
        drivers.append({"tag": tag, "label": label, "summary": f"{tone}（{up} 上行 / {down} 回落）",
                        "evidence": [c["id"] for c in ev[:4]]})

    ids = {c["id"]: c for c in changes}
    beneficiaries: list[str] = []
    pressured: list[str] = []
    pricing: list[str] = []

    def moved(sid: str, direction: str) -> bool:
        c = ids.get(sid)
        return bool(c and not c["stale"] and c["direction"] == direction and
                    (c["z"] is None or abs(c["z"]) >= 0.5))

    if moved("REAL10YEAR", "上行") or moved("ZQ_IMPLIED", "上行"):
        pressured += ["高估值成长（创业板指/科创50）", "外资敏感的核心资产"]
        beneficiaries += ["银行、红利低波等现金流确定方向"]
        pricing.append("实际利率/政策利率预期上行 → 市场在交易贴现率抬升，估值端承压")
    if moved("DXY", "上行"):
        pressured += ["外资定价权较高的板块", "以美元计价成本压力上升的方向"]
        beneficiaries += ["出口链、海外收入占比高的制造"]
        pricing.append("美元走强 → 市场在交易人民币与新兴市场的资金再平衡")
    if moved("T10YIE", "回落") or moved("T5YIE", "回落"):
        beneficiaries += ["成本敏感的中游制造", "利率敏感型内需"]
        pressured += ["资源与上游周期"]
        pricing.append("通胀预期回落 → 市场在交易需求走弱与成本改善")
    if moved("T10YIE", "上行") or moved("T5YIE", "上行"):
        beneficiaries += ["上游资源、涨价链"]
        pressured += ["成本敏感的中游制造"]
        pricing.append("通胀预期上行 → 市场在交易再通胀与政策约束")
    if moved("GOLD_FUT", "上行") or moved("XAUUSD", "上行"):
        beneficiaries += ["黄金、贵金属与避险资产"]
        pricing.append("避险资产走强 → 市场在交易不确定性溢价")
    if moved("T10Y2Y", "上行"):
        beneficiaries += ["顺周期、金融"]
        pricing.append("曲线陡峭化 → 市场在交易增长修复预期")
    if not pricing:
        pricing.append("本期主要指标变化幅度均未达显著阈值，市场预期暂未出现方向性重定价")

    headline = "；".join(f"{c['label']}{c['direction']}{c['delta_text']}" for c in top[:3]) or "数据不足，暂无法给出变化概览"
    return {
        "headline": headline,
        "as_of": snap.get("as_of"),
        "changes": top,
        "drivers": drivers,
        "a_share": {
            "beneficiaries": list(dict.fromkeys(beneficiaries)) or ["本期无明确受益方向"],
            "pressured": list(dict.fromkeys(pressured)) or ["本期无明确承压方向"],
            "pricing": pricing,
            "caveat": "一期仅接入海外与商品数据，中国宏观与A股内部结构未纳入；以上为规则映射，不构成投资建议。",
        },
        "window_note": "日频按近20个交易日，周频近4周，月频近3月；收益率变化用 bp，价格/指数用 %。",
    }
