"""规则解释层: 变化雷达 → 驱动归因 → A股映射（二期覆盖 02-05 模块）。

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
    # 01 利率与货币政策
    "DGS2": "monetary", "EFFR": "monetary", "DFEDTARU": "monetary", "DFEDTARL": "monetary",
    "ZQ_IMPLIED": "monetary", "DFII10": "monetary", "REAL5YEAR": "monetary", "REAL7YEAR": "monetary",
    "REAL10YEAR": "monetary", "T10Y2Y": "growth", "DGS10": "growth", "DGS30": "credit",
    "REAL20YEAR": "credit", "REAL30YEAR": "credit", "T5YIE": "inflation",
    "T10YIE": "inflation", "T5YIFR": "inflation", "DXY": "safehaven",
    "XAUUSD": "safehaven", "GOLD_FUT": "safehaven",
    # 02 流动性与汇率
    "DXY_K": "safehaven", "USDJPY": "safehaven", "USDCNH": "safehaven", "DTWEXBGS": "safehaven",
    "NFCI": "credit", "WALCL": "monetary", "WRESBAL": "monetary", "RPONTSYD": "monetary",
    "WTREGEN": "credit", "US_NETLIQ": "monetary", "BAMLC0A0CM": "credit",
    "BAMLH0A0HYM2": "credit", "VIXCLS": "safehaven",
    # 03 商品与避险
    "SILVER_FUT": "safehaven", "WTI_FUT": "inflation", "DCOILWTICO": "inflation",
    "DCOILBRENTEU": "inflation", "COPPER_FUT": "growth", "PALLFNFINDEXM": "inflation",
    # 04 美国基本面
    "PAYEMS_CHG": "growth", "UNRATE": "growth", "CES0500000003": "inflation",
    "CPI_YOY": "inflation", "CORE_CPI_YOY": "inflation", "CORE_PCE_YOY": "inflation",
    "RSAFS": "growth", "INDPRO": "growth", "UMCSENT": "growth", "HOUST": "growth",
    # 05 中国宏观与A股映射
    "CN_SR_YOY": "credit", "CN_M1_YOY": "credit", "CN_M2_YOY": "credit",
    "CN_PPIRM_YOY": "inflation", "CN_PMI": "growth", "CN_PMI_NEW": "growth",
    "CN_10Y": "monetary", "CN_2Y": "monetary", "USCN10_SPREAD": "monetary",
    "USCN2_SPREAD": "monetary",
}

# 变化雷达的候选池（按模块分组，仍只挑最显著的 6 条进 facts）
WATCH = [
    "DXY", "REAL10YEAR", "DGS2", "DGS10", "DGS30", "T5YIE", "T10YIE", "T5YIFR",
    "EFFR", "ZQ_IMPLIED", "T10Y2Y", "GOLD_FUT",
    "DXY_K", "USDJPY", "USDCNH", "NFCI", "WALCL", "WRESBAL", "RPONTSYD", "WTREGEN",
    "BAMLC0A0CM", "BAMLH0A0HYM2", "VIXCLS",
    "SILVER_FUT", "DCOILWTICO", "DCOILBRENTEU", "WTI_FUT", "COPPER_FUT",
    "CPI_YOY", "CORE_CPI_YOY", "CORE_PCE_YOY", "PAYEMS_CHG", "UNRATE", "RSAFS",
    "INDPRO", "UMCSENT",
    "CN_SR_YOY", "CN_M1_YOY", "CN_M2_YOY", "CN_PPIRM_YOY", "CN_PMI", "CN_PMI_NEW",
    "USCN10_SPREAD", "CN_10Y",
]

_LOOKBACK = {"daily": 20, "weekly": 4, "monthly": 3, "quarterly": 2}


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


def _points(s: dict[str, Any]) -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    for p in s.get("points") or []:
        if isinstance(p, (list, tuple)) and len(p) == 2:
            try:
                out.append((str(p[0]), float(p[1])))
            except (TypeError, ValueError):
                continue
    return out


def _fmt_bp(v: float) -> str:
    return f"{'+' if v >= 0 else ''}{v:.0f}bp"


def _fmt_pct(v: float) -> str:
    return f"{'+' if v >= 0 else ''}{v:.2f}%"


def structural_notes(series: dict[str, Any]) -> list[dict[str, Any]]:
    """跨序列的结构性观察：只做已落盘数值的确定性比较，不引入外部数字。

    用户关心的两类问题（中美 2Y/10Y 利差相对关系、人民币升值与出口链归因）
    放在这里，既进全局 facts 也进对应模块的 AI 解读，避免规则层与 AI 层各说一套。
    """
    notes: list[dict[str, Any]] = []

    # 1. 中美利差 2Y / 10Y 的相对关系与隐含假设
    s2, s10 = series.get("USCN2_SPREAD"), series.get("USCN10_SPREAD")
    if s2 and s10:
        p2, p10 = dict(_points(s2)), dict(_points(s10))
        common = sorted(set(p2) & set(p10))
        if len(common) >= 30:
            start, end = common[0], common[-1]
            gap_now = (p2[end] - p10[end]) * 100
            gap_start = (p2[start] - p10[start]) * 100
            d2 = (p2[end] - p2[start]) * 100
            d10 = (p10[end] - p10[start]) * 100
            flipped = gap_now * gap_start < 0
            text = (
                f"共同日期 {start} ~ {end} 内，2Y 利差 {_fmt_bp(d2)}、10Y 利差 {_fmt_bp(d10)}，"
                f"当前 2Y 减 10Y 为 {_fmt_bp(gap_now)}（期初 {_fmt_bp(gap_start)}）。"
                + ("两端相对高低已发生反转。" if flipped else "两端相对高低未反转。")
                + f"近20个交易日：2Y {_fmt_bp(s2.get('delta') or 0)}、10Y {_fmt_bp(s10.get('delta') or 0)}。"
            )
            assumption = (
                "隐含假设是「短端政策利率路径差主导、长端基本面预期差相对收敛」："
                "2Y 主要定价两地政策利率预期，10Y 还叠加增长、通胀与期限溢价预期。"
                "短端利差高于长端不等于市场对长期增长更乐观，也不等价于人民币或A股方向信号；"
                "需结合 10Y-2Y 期限利差与盈亏平衡通胀率交叉验证。"
            )
            notes.append({"id": "spread_crossover", "label": "中美 2Y / 10Y 利差相对关系",
                          "text": text, "assumption": assumption,
                          "evidence": [f"USCN2_SPREAD {p2[end]:.4f}%", f"USCN10_SPREAD {p10[end]:.4f}%",
                                       f"共同交易日 {len(common)} 个"]})

    # 2. 人民币升值时「出口链受益」归因纠错
    cnh = series.get("USDCNH")
    if cnh and cnh.get("delta") is not None and cnh.get("change_kind") == "pct_change":
        d = float(cnh["delta"])
        dxy = series.get("DXY") or series.get("DXY_K")
        dxy_txt = ""
        if dxy and dxy.get("delta") is not None:
            dxy_txt = f"，同期美元指数 {_fmt_pct(float(dxy['delta']))}（{dxy.get('delta_label') or ''}）"
        if d < 0:
            text = (
                f"USD/CNH 近20个交易日 {_fmt_pct(d)}{dxy_txt}，即人民币对美元升值；"
                "美元同时对一篮子货币走强时，人民币相对一篮子更强（CFETS 指数未接入，不给数值）。"
                "人民币升值对出口链是汇兑与报价竞争力的逆风：海外收入折人民币减少、出口报价相对抬升，"
                "更可能受益的是进口依赖、美元负债与出境航空方向。"
            )
            assumption = (
                "若出口读数强劲，应归因于外需、份额与产品结构等基本面，而非汇率升值；"
                "本页未接入出口金额序列，不做出口数值断言，规则层已把「出口链受益」从人民币升值情形中剔除。"
            )
            notes.append({"id": "cny_export", "label": "人民币升值与出口链归因",
                          "text": text, "assumption": assumption,
                          "evidence": [f"USDCNH {cnh.get('last')}", f"USDCNH 近20日 {_fmt_pct(d)}"]})
    return notes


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

    # A股映射按「与A股相关度」从高到低写入, 最多保留 6 条, 避免被海外次要信号挤掉
    # 中国宏观 / 中美利差 / 人民币
    if moved("CN_SR_YOY", "上行") or moved("CN_M1_YOY", "上行") or moved("CN_PMI_NEW", "上行"):
        beneficiaries += ["顺周期、内需与金融地产链"]
        pricing.append("国内信用与景气改善 → 市场在交易盈利修复预期")
    elif moved("CN_SR_YOY", "回落") or moved("CN_M1_YOY", "回落"):
        pressured += ["内需与顺周期方向"]
        pricing.append("国内信用扩张放缓 → 市场在交易需求偏弱")
    if moved("CN_PPIRM_YOY", "上行"):
        beneficiaries += ["上游资源、涨价链"]
        pressured += ["成本敏感的中游制造"]
    if moved("USCN10_SPREAD", "上行"):
        pressured += ["外资敏感的核心资产"]
        pricing.append("中美利差走阔 → 市场在交易人民币与跨境资金再平衡")
    # USD/CNH 上行 = 人民币贬值; 下行 = 人民币升值。先判定人民币方向再写出口链归因:
    # 曾出现「美元指数走强 → 出口链受益」与「人民币对美元升值」同时成立的自相矛盾输出。
    cny_appreciating = moved("USDCNH", "回落")
    if moved("USDCNH", "上行"):
        pressured += ["外资定价权较高的板块"]
        beneficiaries += ["出口链、海外收入占比高的制造"]
    elif cny_appreciating:
        pressured += ["出口链、海外收入占比高的制造（汇兑逆风）"]
        beneficiaries += ["进口依赖、美元负债、出境航空"]
        pricing.append("人民币对美元升值 → 出口链承受汇兑与报价压力，出口景气属外需驱动")
    # 海外利率 / 美元
    if moved("REAL10YEAR", "上行") or moved("ZQ_IMPLIED", "上行"):
        pressured += ["高估值成长（创业板指/科创50）", "外资敏感的核心资产"]
        beneficiaries += ["银行、红利低波等现金流确定方向"]
        pricing.append("实际利率/政策利率预期上行 → 市场在交易贴现率抬升，估值端承压")
    if moved("DXY", "上行") or moved("DXY_K", "上行"):
        pressured += ["外资定价权较高的板块", "以美元计价成本压力上升的方向"]
        if not cny_appreciating:
            beneficiaries += ["出口链、海外收入占比高的制造"]
        pricing.append("美元走强 → 市场在交易新兴市场资金再平衡；人民币对美元方向以 USD/CNH 单独判定")
    # 通胀：同一驱动标签内先判主导方向, 避免同时输出「回落」和「上行」两条互相矛盾的措辞
    infl = [c for c in changes if c["driver"] == "inflation" and c["direction"] != "基本持平"]
    infl_up = sum(1 for c in infl if c["direction"] == "上行")
    infl_down = len(infl) - infl_up
    if infl_down > infl_up and (moved("T10YIE", "回落") or moved("T5YIE", "回落")
                               or moved("CORE_PCE_YOY", "回落")):
        beneficiaries += ["成本敏感的中游制造", "利率敏感型内需"]
        pressured += ["资源与上游周期"]
        pricing.append("通胀指标整体回落 → 市场在交易需求走弱与成本改善")
    elif infl_up > infl_down and (moved("T10YIE", "上行") or moved("T5YIE", "上行")
                                 or moved("CPI_YOY", "上行")):
        beneficiaries += ["上游资源、涨价链"]
        pressured += ["成本敏感的中游制造"]
        pricing.append("通胀指标整体上行 → 市场在交易再通胀与政策约束")
    elif infl:
        pricing.append("通胀类指标方向分化 → 市场对通胀路径尚未形成一致定价")
    # 流动性 / 信用 / 避险 / 商品
    if moved("BAMLH0A0HYM2", "上行") or moved("BAMLC0A0CM", "上行") or moved("NFCI", "上行"):
        pressured += ["高杠杆、信用敏感方向"]
        pricing.append("信用利差走阔/金融条件收紧 → 市场在交易风险溢价抬升")
    if moved("WALCL", "上行") or moved("WRESBAL", "上行"):
        beneficiaries += ["对全球流动性敏感的成长方向"]
    if moved("GOLD_FUT", "上行") or moved("XAUUSD", "上行") or moved("VIXCLS", "上行"):
        beneficiaries += ["黄金、贵金属与避险资产"]
        pressured += ["高 beta 题材与高波动方向"]
    if moved("DCOILWTICO", "上行") or moved("DCOILBRENTEU", "上行"):
        beneficiaries += ["石油石化、油服"]
        pressured += ["交通运输、化工下游"]
    if moved("COPPER_FUT", "上行"):
        beneficiaries += ["有色、电力设备等顺周期方向"]
    if moved("T10Y2Y", "上行"):
        beneficiaries += ["顺周期、金融"]
    if not pricing:
        pricing.append("本期主要指标变化幅度均未达显著阈值，市场预期暂未出现方向性重定价")
    pricing = list(dict.fromkeys(pricing))
    # 同一方向不能同时出现在「受益」与「承压」里（多条规则叠加时会自相矛盾）
    pressured = list(dict.fromkeys(pressured))
    beneficiaries = [x for x in dict.fromkeys(beneficiaries) if x not in pressured]

    headline = "；".join(f"{c['label']}{c['direction']}{c['delta_text']}" for c in top[:3]) or "数据不足，暂无法给出变化概览"
    return {
        "headline": headline,
        "as_of": snap.get("as_of"),
        "coverage": "已接入美国利率、全球流动性与汇率、商品避险、美国基本面、中国宏观与A股内部结构；未接入 CME FedWatch 概率、通胀掉期、ISM PMI、两融余额与沪深300指数，缺失项在页面明确标注。",
        "changes": top,
        "notes": structural_notes(series),
        "drivers": drivers,
        "a_share": {
            "beneficiaries": beneficiaries or ["本期无明确受益方向"],
            "pressured": pressured or ["本期无明确承压方向"],
            "pricing": pricing[:6],
            "caveat": "以上为规则映射，非因果推断亦非投资建议；混合频率各自按自身窗口计算变化，跨市场指标只在共同日期上对齐。",
        },
        "window_note": "日频按近20个交易日，周频近4周，月频近3月，季频近2季；收益率与同比变化用 bp 或百分点，价格/指数用 %。",
    }


# 模块级规则解读：只使用本模块清单里出现的序列，混合频率各自按自身窗口，
# 结构性观察复用 structural_notes，确保 00 速览与各模块不会互相矛盾。
_FREQ_LABEL = {"daily": "日频", "weekly": "周频", "monthly": "月频", "quarterly": "季频"}


def build_module_facts(snap: dict[str, Any], module: dict[str, Any]) -> dict[str, Any]:
    series = snap.get("series") or {}
    ids: list[str] = []
    for chart in module.get("charts") or []:
        ids += [str(i) for i in chart.get("ids") or []]
    for table in module.get("tables") or []:
        ids += [str(i) for i in table.get("ids") or []]
    ids = list(dict.fromkeys(ids))

    readings: list[dict[str, Any]] = []
    for sid in ids:
        s = series.get(sid)
        if not s or s.get("last") is None or s.get("delta") is None:
            continue
        z = _zscore(s)
        readings.append({
            "id": sid, "label": s["label"], "value": s["last"],
            "direction": _direction(s), "delta": s["delta"], "delta_text": _delta_text(s),
            "window": s["delta_label"], "freq": _FREQ_LABEL.get(s.get("freq"), s.get("freq")),
            "as_of": s["last_date"], "stale": bool(s.get("stale")),
            "driver": DRIVER_LABELS.get(DRIVER_OF.get(sid, ""), ""),
            "z": round(z, 2) if z is not None and math.isfinite(z) else None,
        })
    readings.sort(key=lambda r: (abs(r["z"]) if r["z"] is not None else 0, abs(r["delta"])), reverse=True)
    top = readings[:5]

    insights: list[dict[str, Any]] = []
    for r in top:
        insights.append({
            "id": f"r:{r['id']}", "label": r["label"],
            "text": f"{r['label']}{r['direction']}{r['delta_text']}（{r['window']}，{r['freq']}，截至 {r['as_of']}）"
                    + (f"；归属驱动：{r['driver']}" if r["driver"] else ""),
            "evidence": [f"{r['delta_text']} @ {r['as_of']}"],
        })
    # 结构性观察归属：利差归 05，汇率归因归 02（汇率主模块）与 05（A股映射）
    wants_spread = "USCN2_SPREAD" in ids or "USCN10_SPREAD" in ids
    wants_fx = "USDCNH" in ids or "DXY" in ids or "DXY_K" in ids
    for note in structural_notes(series):
        if note["id"] == "spread_crossover" and not wants_spread:
            continue
        if note["id"] == "cny_export" and not wants_fx:
            continue
        insights.append({"id": note["id"], "label": note["label"],
                         "text": note["text"], "assumption": note["assumption"],
                         "evidence": note["evidence"]})

    freqs = sorted({r["freq"] for r in readings})
    headline = "；".join(f"{r['label']}{r['direction']}{r['delta_text']}" for r in top[:3]) or "本模块数据不足"
    return {
        "scope": "module", "n": module.get("n"), "title": module.get("title"),
        "as_of": snap.get("as_of"),
        "coverage": f"本模块 {len(readings)} 条可用序列 / {len(ids)} 条清单序列；频率：{'、'.join(freqs) or '无'}。",
        "headline": headline,
        "insights": insights[:8],
        "readings": top,
        "caveat": "模块级解读只使用本模块已落盘序列与各自发布日期；混合频率不混算，跨市场指标只在共同日期对齐。AI 仅补充措辞，不新增数值与投资建议。",
    }
