"""宏观序列取数、落盘缓存与 fail-closed 口径归一。

数据源按能力路由, 不伪装成核心 Provider dataset:
  - FRED fredgraph.csv (免密钥, 公开 CSV)
  - 美国财政部 daily_treasury_real_yield_curve XML
  - WeStock CLI (本机 Go CLI, --json 输出原始 JSON)
  - api.gold-api.com (现货金银快照)

口径: 每个序列保留自己的发布日期; 拒绝未来日期; WeStock 当日未完成 bar
一律剔除; 缺数据保持空序列并标记 stale, 不插值、不编造。
"""
from __future__ import annotations

import json
import math
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx

FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}"
TREASURY_URL = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
    "pages/xml?data=daily_treasury_real_yield_curve&field_tdr_date_value={year}"
)
GOLD_URL = "https://api.gold-api.com/price/{symbol}"
HTTP_TIMEOUT = 20.0
WESTOCK_TIMEOUT = 40.0
CACHE_TTL = 1800.0
_MAX_POINTS = 400

# id -> (label, unit, freq, change_kind, group)
# unit: pct(百分数/收益率), index, price; change_kind: diff_bp / pct_change / diff
FRED_CATALOG: dict[str, tuple[str, str, str, str, str]] = {
    "DGS2": ("2Y 美债名义收益率", "pct", "daily", "diff_bp", "nominal"),
    "DGS10": ("10Y 美债名义收益率", "pct", "daily", "diff_bp", "nominal"),
    "DGS30": ("30Y 美债名义收益率", "pct", "daily", "diff_bp", "nominal"),
    "DFII10": ("10Y 美债实际收益率 (TIPS)", "pct", "daily", "diff_bp", "real"),
    "T5YIE": ("5Y 盈亏平衡通胀率", "pct", "daily", "diff_bp", "breakeven"),
    "T10YIE": ("10Y 盈亏平衡通胀率", "pct", "daily", "diff_bp", "breakeven"),
    "T5YIFR": ("5Y5Y 远期通胀预期", "pct", "daily", "diff_bp", "breakeven"),
    "EFFR": ("有效联邦基金利率", "pct", "daily", "diff_bp", "policy"),
    "DFEDTARU": ("联邦基金目标区间上限", "pct", "daily", "diff_bp", "policy"),
    "DFEDTARL": ("联邦基金目标区间下限", "pct", "daily", "diff_bp", "policy"),
    "T10Y2Y": ("10Y-2Y 期限利差", "pct", "daily", "diff_bp", "policy"),
}

REAL_CURVE_TENORS = ["5YEAR", "7YEAR", "10YEAR", "20YEAR", "30YEAR"]
WESTOCK_KLINE = {
    "ZQ_IMPLIED": ("fuZQ", "市场隐含政策利率 (30天联邦基金期货)", "pct", "policy", "diff_bp", True),
    "GOLD_FUT": ("fuGC", "COMEX 黄金期货", "price", "commodity", "pct_change", False),
}

GROUPS = {
    "nominal": {"label": "2Y / 10Y / 30Y 美债名义收益率", "note": "FRED 每日国债收益率, 单位 %"},
    "real": {"label": "5Y / 7Y / 10Y / 20Y / 30Y 实际收益率", "note": "美国财政部 TIPS 实际收益率曲线, 单位 %"},
    "breakeven": {"label": "盈亏平衡通胀率与远期通胀预期", "note": "FRED breakeven, 单位 %; 2Y breakeven 无公开免密钥序列, 不伪造"},
    "policy": {"label": "联邦基金利率预期", "note": "目标区间 / EFFR / ZQ 期货隐含利率 / 2Y 收益率"},
    "commodity": {"label": "商品与避险 (一期辅助)", "note": "主力连续合约, 换月可能跳空"},
}

CARDS = [
    {"id": "DXY", "label": "美元指数 DXY", "series": "DXY", "spark": "DXY", "unit": "index", "change_kind": "pct_change"},
    {"id": "REAL10", "label": "10Y 实际利率", "series": "REAL10YEAR", "spark": "REAL10YEAR", "unit": "pct", "change_kind": "diff_bp"},
    {"id": "GOLD", "label": "黄金现货 XAU/USD", "series": "XAUUSD", "spark": "GOLD_FUT", "unit": "price", "change_kind": "pct_change",
     "note": "现价来自 gold-api; 近20日变化以 COMEX 黄金期货近似"},
]

_LOCK = threading.Lock()
_DATA_DIR: Path | None = None


def configure(data_dir: Path) -> None:
    global _DATA_DIR
    _DATA_DIR = Path(data_dir) / "macro"


def _cache_path() -> Path | None:
    if _DATA_DIR is None:
        return None
    return _DATA_DIR / "snapshot.json"


def _today() -> date:
    return date.today()


def _parse_date(raw: str) -> str | None:
    raw = (raw or "").strip()[:10]
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        return None


def _points_from_pairs(pairs: list[tuple[str, float]], *, drop_today: bool = False) -> list[list[Any]]:
    """排序去重、拒绝未来日期; drop_today 剔除当日未完成 bar。"""
    today = _today().isoformat()
    seen: dict[str, float] = {}
    for d, v in pairs:
        if d is None or d > today or (drop_today and d == today):
            continue
        if not math.isfinite(v):
            continue
        seen[d] = v
    return [[d, seen[d]] for d in sorted(seen)][-_MAX_POINTS:]


def _http_csv(url: str) -> str:
    with httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=True) as client:
        r = client.get(url)
        r.raise_for_status()
        return r.text


def _fetch_fred(sid: str) -> list[list[Any]]:
    text = _http_csv(FRED_URL.format(sid=sid))
    pairs: list[tuple[str, float]] = []
    for line in text.splitlines()[1:]:
        parts = line.strip().split(",")
        if len(parts) < 2 or parts[1] in (".", "", "NA"):
            continue
        d = _parse_date(parts[0])
        if d is None:
            continue
        try:
            pairs.append((d, float(parts[1])))
        except ValueError:
            continue
    return _points_from_pairs(pairs)


def _fetch_treasury_real() -> dict[str, list[list[Any]]]:
    ns = {"d": "http://schemas.microsoft.com/ado/2007/08/dataservices",
          "m": "http://schemas.microsoft.com/ado/2007/08/dataservices/metadata"}
    out: dict[str, list[tuple[str, float]]] = {f"REAL{t}": [] for t in REAL_CURVE_TENORS}
    year = _today().year
    for y in (year - 1, year):
        root = ET.fromstring(_http_csv(TREASURY_URL.format(year=y)))
        for props in root.findall(".//m:properties", ns):
            raw = props.findtext("d:NEW_DATE", default="", namespaces=ns)
            d = _parse_date(raw)
            if d is None:
                continue
            for tenor in REAL_CURVE_TENORS:
                raw_v = props.findtext(f"d:TC_{tenor}", default="", namespaces=ns)
                if not raw_v:
                    continue
                try:
                    out[f"REAL{tenor}"].append((d, float(raw_v)))
                except ValueError:
                    continue
    return {k: _points_from_pairs(v) for k, v in out.items()}


def _westock(args: list[str]) -> Any:
    proc = subprocess.run(["westock", "--json", *args], capture_output=True, text=True,
                          timeout=WESTOCK_TIMEOUT, check=True)
    return json.loads(proc.stdout)


def _fetch_westock_dxy() -> list[list[Any]]:
    rows = _westock(["macro", "indicator", "us_usd_index", "--date", _today().isoformat(), "--limit", "80"])
    pairs = []
    for r in rows or []:
        d = _parse_date(str(r.get("EndDate", "")))
        # EndDate 形如 20261204
        if d is None:
            raw = str(r.get("EndDate", ""))
            if len(raw) == 8 and raw.isdigit():
                d = _parse_date(f"{raw[:4]}-{raw[4:6]}-{raw[6:]}")
        v = r.get("DXY")
        if d and isinstance(v, (int, float)):
            pairs.append((d, float(v)))
    return _points_from_pairs(pairs, drop_today=False)


def _fetch_westock_kline(code: str, *, implied: bool) -> list[list[Any]]:
    rows = _westock(["kline", code, "--period", "day", "--limit", "120"])
    pairs = []
    for r in rows or []:
        d = _parse_date(str(r.get("date", "")))
        v = r.get("last")
        if d and isinstance(v, (int, float)):
            pairs.append((d, 100.0 - float(v) if implied else float(v)))
    return _points_from_pairs(pairs, drop_today=True)


def _fetch_spot(symbol: str) -> tuple[float, str] | None:
    with httpx.Client(timeout=HTTP_TIMEOUT) as client:
        r = client.get(GOLD_URL.format(symbol=symbol))
        r.raise_for_status()
        d = r.json()
    price = d.get("price")
    if not isinstance(price, (int, float)):
        return None
    stamp = str(d.get("updatedAt", ""))[:10]
    return float(price), _parse_date(stamp) or _today().isoformat()


def _series_meta(sid: str, label: str, unit: str, freq: str, change_kind: str,
                 group: str, source: str) -> dict[str, Any]:
    return {"id": sid, "label": label, "unit": unit, "freq": freq,
            "change_kind": change_kind, "group": group, "source": source}


def _catalog() -> dict[str, dict[str, Any]]:
    cat: dict[str, dict[str, Any]] = {}
    for sid, (label, unit, freq, kind, group) in FRED_CATALOG.items():
        cat[sid] = _series_meta(sid, label, unit, freq, kind, group, "FRED")
    for tenor in REAL_CURVE_TENORS:
        sid = f"REAL{tenor}"
        cat[sid] = _series_meta(sid, f"{tenor.replace('YEAR','Y')} 实际收益率 (TIPS)", "pct", "daily", "diff_bp", "real", "美国财政部")
    cat["DXY"] = _series_meta("DXY", "美元指数 DXY", "index", "daily", "pct_change", "cards", "WeStock")
    cat["XAUUSD"] = _series_meta("XAUUSD", "黄金现货 XAU/USD", "price", "daily", "pct_change", "cards", "gold-api")
    for sid, (_code, label, unit, group, kind, _imp) in WESTOCK_KLINE.items():
        cat[sid] = _series_meta(sid, label, unit, "daily", kind, group, "WeStock")
    return cat


_LOOKBACK = {"daily": 20, "weekly": 4, "monthly": 3}
_LOOKBACK_LABEL = {"daily": "近20个交易日", "weekly": "近4周", "monthly": "近3月"}


def _finalize(meta: dict[str, Any], points: list[list[Any]]) -> dict[str, Any]:
    n = _LOOKBACK.get(meta["freq"], 20)
    last = points[-1][1] if points else None
    last_date = points[-1][0] if points else None
    base = points[-1 - n][1] if len(points) > n else None
    delta = None
    if last is not None and base is not None:
        if meta["change_kind"] == "diff_bp":
            delta = (last - base) * 100.0
        elif meta["change_kind"] == "pct_change":
            delta = (last / base - 1.0) * 100.0 if base else None
        else:
            delta = last - base
    stale = None
    if last_date:
        stale = (_today() - date.fromisoformat(last_date)).days
    return {**meta, "points": points, "last": last, "last_date": last_date,
            "delta": delta, "delta_label": _LOOKBACK_LABEL.get(meta["freq"], "近20期"),
            "stale_days": stale}


def _read_cache() -> dict[str, Any] | None:
    p = _cache_path()
    if not p or not p.exists():
        return None
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _write_cache(data: dict[str, Any]) -> None:
    p = _cache_path()
    if not p:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    tmp.replace(p)


def _build_cards(series: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for card in CARDS:
        value = series.get(card["series"]) or {}
        spark = series.get(card["spark"]) or {}
        out.append({**card,
                    "value": value.get("last"), "date": value.get("last_date"),
                    "delta": spark.get("delta"), "delta_label": spark.get("delta_label"),
                    "source": value.get("source"), "points": spark.get("points") or [],
                    "stale": bool(value.get("stale") or spark.get("stale"))})
    return out


def _collect() -> dict[str, Any]:
    cat = _catalog()
    raw: dict[str, list[list[Any]]] = {}
    sources: list[dict[str, Any]] = []
    errors: list[str] = []

    def run(source_id: str, label: str, fn) -> None:
        try:
            fn()
            sources.append({"id": source_id, "label": label, "ok": True, "error": None})
        except Exception as exc:  # 单源失败不影响其他源
            msg = f"{label}: {type(exc).__name__}: {str(exc)[:160]}"
            errors.append(msg)
            sources.append({"id": source_id, "label": label, "ok": False, "error": msg})

    for sid in FRED_CATALOG:
        run(f"fred:{sid}", f"FRED {sid}", lambda s=sid: raw.__setitem__(s, _fetch_fred(s)))
    run("treasury", "美国财政部实际收益率曲线",
        lambda: raw.update(_fetch_treasury_real()))
    run("westock:dxy", "WeStock 美元指数", lambda: raw.__setitem__("DXY", _fetch_westock_dxy()))
    for sid, (code, _l, _u, _g, _k, implied) in WESTOCK_KLINE.items():
        run(f"westock:{code}", f"WeStock {code}",
            lambda s=sid, c=code, imp=implied: raw.__setitem__(s, _fetch_westock_kline(c, implied=imp)))
    run("gold-api", "gold-api 黄金现货", lambda: raw.__setitem__("XAUUSD", _spot_points()))

    # 失败源回退到上次缓存的序列, 保留数值但标记 stale
    previous = _read_cache() or {}
    prev_series = previous.get("series") or {}
    series: dict[str, Any] = {}
    for sid, meta in cat.items():
        pts = raw.get(sid) or []
        stale = not pts
        if stale and isinstance(prev_series.get(sid), dict):
            pts = prev_series[sid].get("points") or []
        series[sid] = _finalize(meta, pts)
        series[sid]["stale"] = stale

    # 现货快照是盘中值, 不参与 as_of; as_of 取已确认日序列的最新发布日期
    dates = [s["last_date"] for sid, s in series.items() if s["last_date"] and sid != "XAUUSD"]
    as_of = max(dates) if dates else _today().isoformat()
    return {
        "as_of": as_of,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "groups": GROUPS, "cards": _build_cards(series), "series": series,
        "status": {"sources": sources, "errors": errors,
                   "note": "各序列保留自己的发布日期; 当日未完成 bar 已剔除; 缺数据不插值。"},
    }


def _spot_points() -> list[list[Any]]:
    spot = _fetch_spot("XAU")
    if not spot:
        return []
    price, day = spot
    return _points_from_pairs([(day, price)])


def load_snapshot(force: bool = False) -> dict[str, Any]:
    """读缓存; 超过 TTL 或 force 时重新取数 (带进程内互斥)。"""
    with _LOCK:
        cached = _read_cache()
        age = time.time() - (cached.get("_ts") or 0) if cached else math.inf
        if cached and not force and age < CACHE_TTL:
            return _public(cached)
        snap = _collect()
        snap["_ts"] = time.time()
        _write_cache(snap)
        return _public(snap)


def _public(snap: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in snap.items() if k != "_ts"}


def cache_age() -> float | None:
    cached = _read_cache()
    if not cached or not cached.get("_ts"):
        return None
    return round(time.time() - cached["_ts"], 1)


def explanation_path() -> Path | None:
    p = _cache_path()
    return p.with_name("explanation.json") if p else None
