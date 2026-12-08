"""宏观序列取数、落盘缓存与 fail-closed 口径归一（二期：模块 02-05）。

数据源按能力路由, 不伪装成核心 Provider dataset:
  - FRED fredgraph.csv (免密钥, 公开 CSV)
  - 美国财政部 daily_treasury_real_yield_curve XML
  - WeStock CLI (本机 Go CLI, --json 输出原始 JSON)
  - api.gold-api.com (现货金银快照)
  - 宿主本地 parquet (只读, A股内部结构)

口径: 每个序列保留自己的发布日期; WeStock 结构化宏观保留 INFO_DATE 公告日,
公告日未到的行直接丢弃; 拒绝未来日期; WeStock 当日未完成 bar 一律剔除;
缺数据保持空序列并标记 stale, 不插值、不编造。混合频率分别用日20/周4/月3/季2。
"""
from __future__ import annotations

import json
import math
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx

from . import macro_local

FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}"
TREASURY_URL = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
    "pages/xml?data=daily_treasury_real_yield_curve&field_tdr_date_value={year}"
)
GOLD_URL = "https://api.gold-api.com/price/{symbol}"
HTTP_TIMEOUT = 20.0
WESTOCK_TIMEOUT = 40.0
# 宏观序列以日/周/月频发布, 6 小时足够覆盖一个交易日的发布节奏;
# 过期后走 stale-while-revalidate: 先返回落盘快照, 后台线程慢慢刷新。
CACHE_TTL = 6 * 3600.0
_MAX_POINTS = 400

# id -> (label, unit, freq, change_kind, group)
# unit: pct(百分数/收益率), index, price, fx, mn_usd, trn_usd, k
# change_kind: diff_bp / pct_change / diff
FRED_CATALOG: dict[str, tuple[str, str, str, str, str]] = {
    # 01 美国货币政策与利率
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
    # 02 全球流动性与汇率
    "DTWEXBGS": ("美元广义贸易加权指数", "index", "daily", "pct_change", "liquidity"),
    "DEXJPUS": ("美元兑日元 (FRED)", "fx", "daily", "pct_change", "liquidity"),
    "DEXCHUS": ("美元兑人民币 (FRED)", "fx", "daily", "pct_change", "liquidity"),
    "NFCI": ("芝加哥联储金融条件指数", "index", "weekly", "diff", "liquidity"),
    "WALCL": ("美联储总资产", "mn_usd", "weekly", "pct_change", "liquidity"),
    "WRESBAL": ("银行准备金", "mn_usd", "weekly", "pct_change", "liquidity"),
    "RPONTSYD": ("ON RRP 余额", "trn_usd", "daily", "diff", "liquidity"),
    "WTREGEN": ("财政部一般账户 TGA", "mn_usd", "weekly", "pct_change", "liquidity"),
    "BAMLC0A0CM": ("美国投资级信用利差", "pct", "daily", "diff_bp", "credit"),
    "BAMLH0A0HYM2": ("美国高收益信用利差", "pct", "daily", "diff_bp", "credit"),
    "VIXCLS": ("VIX 波动率指数", "index", "daily", "pct_change", "safehaven"),
    # 03 商品与避险资产
    "DCOILWTICO": ("WTI 原油现货", "price", "daily", "pct_change", "commodity"),
    "DCOILBRENTEU": ("Brent 原油现货", "price", "daily", "pct_change", "commodity"),
    "PALLFNFINDEXM": ("IMF 全球商品价格指数", "index", "monthly", "pct_change", "commodity"),
    # 04 美国经济基本面
    "PAYEMS": ("非农就业人数", "k", "monthly", "diff", "us_growth"),
    "UNRATE": ("失业率", "pct", "monthly", "diff_bp", "us_growth"),
    "CES0500000003": ("平均时薪", "price", "monthly", "pct_change", "us_growth"),
    "CPIAUCSL": ("CPI 指数", "index", "monthly", "pct_change", "us_inflation"),
    "CPILFESL": ("核心 CPI 指数", "index", "monthly", "pct_change", "us_inflation"),
    "PCEPILFE": ("核心 PCE 指数", "index", "monthly", "pct_change", "us_inflation"),
    "RSAFS": ("零售销售", "mn_usd", "monthly", "pct_change", "us_growth"),
    "INDPRO": ("工业生产指数", "index", "monthly", "pct_change", "us_growth"),
    "UMCSENT": ("密歇根消费者信心", "index", "monthly", "diff", "us_growth"),
    "HOUST": ("新屋开工", "k", "monthly", "pct_change", "us_growth"),
    "A191RL1Q225SBEA": ("实际 GDP 环比折年率", "pct", "quarterly", "diff", "us_growth"),
}

# 由 FRED 原始序列派生的口径（只做确定性算术, 不引入外部数值）
DERIVED_YOY = {
    "CPI_YOY": ("CPIAUCSL", "CPI 同比", "pct", "monthly", "diff", "us_inflation"),
    "CORE_CPI_YOY": ("CPILFESL", "核心 CPI 同比", "pct", "monthly", "diff", "us_inflation"),
    "CORE_PCE_YOY": ("PCEPILFE", "核心 PCE 同比", "pct", "monthly", "diff", "us_inflation"),
}
DERIVED_DIFF = {
    "PAYEMS_CHG": ("PAYEMS", "非农新增就业", "k", "monthly", "diff", "us_growth"),
}

REAL_CURVE_TENORS = ["5YEAR", "7YEAR", "10YEAR", "20YEAR", "30YEAR"]
# sid -> (WeStock 代码, label, unit, group, change_kind, 是否 100-价格 换算)
WESTOCK_KLINE = {
    "ZQ_IMPLIED": ("fuZQ", "市场隐含政策利率 (30天联邦基金期货)", "pct", "policy", "diff_bp", True),
    "GOLD_FUT": ("fuGC", "COMEX 黄金期货", "price", "commodity", "pct_change", False),
    "DXY_K": ("fxDINIW", "美元指数 DXY (日K)", "index", "liquidity", "pct_change", False),
    "USDJPY": ("fxUSDJPY", "美元兑日元 USD/JPY", "fx", "liquidity", "pct_change", False),
    "USDCNH": ("fxCNH", "美元兑离岸人民币 USD/CNH", "fx", "liquidity", "pct_change", False),
    "SILVER_FUT": ("fuSI", "COMEX 白银期货", "price", "commodity", "pct_change", False),
    "WTI_FUT": ("fuCL", "NYMEX WTI 原油期货", "price", "commodity", "pct_change", False),
    "COPPER_FUT": ("fuHG", "COMEX 铜期货", "price", "commodity", "pct_change", False),
}
# sid -> (短名, 统计期字段, 公告日字段, 取值字段, label, unit, freq, change_kind, group)
WESTOCK_INDICATOR = {
    "CN_M1_YOY": ("cn_fundquantity", "CURV_END_DATE", "CURV_INFO_DATE", "CURV_M1_YOY",
                  "M1 同比", "pct", "monthly", "diff", "cn_macro"),
    "CN_M2_YOY": ("cn_fundquantity", "CURV_END_DATE", "CURV_INFO_DATE", "CURV_M2_YOY",
                  "M2 同比", "pct", "monthly", "diff", "cn_macro"),
    "CN_SR_YOY": ("cn_financing", "FINANCING_END_DATE", "FINANCING_INFO_DATE", "FINANCING_SR_SIZE_YOY",
                  "社融存量同比", "pct", "monthly", "diff", "cn_macro"),
    "CN_PPIRM_YOY": ("cn_cpi_ppi", "CPI_END_DATE", "CPI_INFO_DATE", "PPIRM_PPIRM_YOY",
                     "PPI 购进价格同比", "pct", "monthly", "diff", "cn_macro"),
    "CN_PMI": ("cn_pmi", "PMI_END_DATE", "PMI_INFO_DATE", "PMI_PMI_MANU",
               "制造业 PMI", "index", "monthly", "diff", "cn_macro"),
    "CN_PMI_NEW": ("cn_pmi", "PMI_END_DATE", "PMI_INFO_DATE", "PMI_PMI_MANU_ORDER_NEW",
                   "制造业 PMI 新订单", "index", "monthly", "diff", "cn_macro"),
    "CN_10Y": ("cn_yield_curve", "YTM_END_DATE", "YTM_INFO_DATE", "YTM_YIELD_10Y",
               "中国 10Y 国债收益率", "pct", "daily", "diff_bp", "cn_rates"),
    "CN_2Y": ("cn_yield_curve", "YTM_END_DATE", "YTM_INFO_DATE", "YTM_YIELD_2Y",
              "中国 2Y 国债收益率", "pct", "daily", "diff_bp", "cn_rates"),
    "US_NETLIQ": ("us_fed_netliquidity", "EndDate", None, "NetLiquidity",
                  "美联储净流动性 (最新快照)", "mn_usd", "weekly", "pct_change", "liquidity"),
}
# sid -> (海外序列, 国内序列, label)
SPREADS = {
    "USCN10_SPREAD": ("DGS10", "CN_10Y", "中美 10Y 国债利差"),
    "USCN2_SPREAD": ("DGS2", "CN_2Y", "中美 2Y 国债利差"),
}

GROUPS = {
    "nominal": {"label": "2Y / 10Y / 30Y 美债名义收益率", "note": "FRED 每日国债收益率, 单位 %"},
    "real": {"label": "5Y / 7Y / 10Y / 20Y / 30Y 实际收益率", "note": "美国财政部 TIPS 实际收益率曲线, 单位 %"},
    "breakeven": {"label": "盈亏平衡通胀率与远期通胀预期", "note": "FRED breakeven, 单位 %; 2Y breakeven 无公开免密钥序列, 不伪造"},
    "policy": {"label": "联邦基金利率预期", "note": "目标区间 / EFFR / ZQ 期货隐含利率 / 2Y 收益率"},
}

CARDS = [
    {"id": "DXY", "label": "美元指数 DXY", "series": "DXY", "spark": "DXY", "unit": "index", "change_kind": "pct_change"},
    {"id": "REAL10", "label": "10Y 实际利率", "series": "REAL10YEAR", "spark": "REAL10YEAR", "unit": "pct", "change_kind": "diff_bp"},
    {"id": "GOLD", "label": "黄金现货 XAU/USD", "series": "XAUUSD", "spark": "GOLD_FUT", "unit": "price", "change_kind": "pct_change",
     "note": "现价来自 gold-api; 近20日变化以 COMEX 黄金期货近似"},
]

# 二期模块定义：前端按此渲染，避免前后端各维护一份图表清单
MODULES: list[dict[str, Any]] = [
    {
        "n": "02", "title": "全球流动性与汇率",
        "note": "核心监测：美元强弱 · 日元 · 美元融资环境",
        "charts": [
            {"title": "美元与汇率（起点=100）", "ids": ["DXY_K", "USDJPY", "USDCNH", "DTWEXBGS"], "rebased": True,
             "note": "不同量纲，按各自起点归一为 100 后比较相对变化"},
            {"title": "美元融资环境（起点=100）", "ids": ["WALCL", "WRESBAL", "RPONTSYD", "WTREGEN", "US_NETLIQ"], "rebased": True,
             "note": "总资产/准备金/TGA 单位百万美元，ON RRP 单位万亿美元，净流动性为最新快照"},
            {"title": "金融条件与信用·避险（起点=100）", "ids": ["NFCI", "BAMLC0A0CM", "BAMLH0A0HYM2", "VIXCLS"], "rebased": True,
             "note": "NFCI 为周频、其余为日频，归一后只比较方向与幅度"},
        ],
        "tables": [{"title": "关键读数", "ids": ["DXY_K", "USDJPY", "USDCNH", "DTWEXBGS", "DEXJPUS", "DEXCHUS",
                                                  "NFCI", "WALCL", "WRESBAL", "RPONTSYD", "WTREGEN", "US_NETLIQ",
                                                  "BAMLC0A0CM", "BAMLH0A0HYM2", "VIXCLS"]}],
        "footnote": "USD/JPY 与 USD/CNH 优先用 WeStock 外汇日K（当日未完成 bar 已剔除）；FRED DEXJPUS/DEXCHUS 更新较慢，仅作为交叉核对保留并各自标注发布日期。CME FedWatch 概率不可得，未替代。",
    },
    {
        "n": "03", "title": "商品与避险资产",
        "note": "核心监测：黄金 · 白银 · 原油 · 铜",
        "charts": [
            {"title": "黄金与白银（起点=100）", "ids": ["GOLD_FUT", "SILVER_FUT", "XAUUSD"], "rebased": True,
             "note": "COMEX 主力连续期货 + 现货金快照"},
            {"title": "原油：WTI / Brent / NYMEX 期货（起点=100）", "ids": ["DCOILWTICO", "DCOILBRENTEU", "WTI_FUT"], "rebased": True,
             "note": "FRED 现货与 NYMEX 期货口径不同，归一后比较"},
            {"title": "铜与全球商品指数（起点=100）", "ids": ["COPPER_FUT", "PALLFNFINDEXM"], "rebased": True,
             "note": "COMEX 铜期货为日频，IMF 商品指数为月频"},
        ],
        "tables": [{"title": "关键读数", "ids": ["XAUUSD", "GOLD_FUT", "SILVER_FUT", "DCOILWTICO",
                                                  "DCOILBRENTEU", "WTI_FUT", "COPPER_FUT", "PALLFNFINDEXM"]}],
        "footnote": "LME 铜 (hf_CAD) 与 Brent 期货 (hf_OIL) 的 WeStock hf_ 合约仅提供实时报价、无历史K线；已用 COMEX 铜期货与 FRED Brent 现货替代并明确标注，不以推测值冒充。主力连续合约换月可能跳空。",
    },
    {
        "n": "04", "title": "美国经济基本面",
        "note": "核心监测：增长 · 就业 · 通胀（回答过热 / 软着陆 / 衰退）",
        "charts": [
            {"title": "就业（起点=100）", "ids": ["PAYEMS_CHG", "UNRATE", "CES0500000003"], "rebased": True,
             "note": "非农新增(千人) / 失业率(%) / 平均时薪(美元)，月频"},
            {"title": "通胀：CPI / 核心CPI / 核心PCE 同比", "ids": ["CPI_YOY", "CORE_CPI_YOY", "CORE_PCE_YOY"],
             "note": "由 FRED 定基指数做 12 期同比派生，单位 %，月频"},
            {"title": "增长（起点=100）", "ids": ["RSAFS", "INDPRO", "UMCSENT", "HOUST"], "rebased": True,
             "note": "零售销售 / 工业生产 / 消费者信心 / 新屋开工，月频"},
        ],
        "tables": [{"title": "关键读数", "ids": ["PAYEMS_CHG", "UNRATE", "CES0500000003", "CPI_YOY",
                                                  "CORE_CPI_YOY", "CORE_PCE_YOY", "RSAFS", "INDPRO",
                                                  "UMCSENT", "HOUST", "A191RL1Q225SBEA"]}],
        "footnote": "ISM 制造业/服务业 PMI 无免密钥 FRED 序列（NAPM 已停用、实测 404），未用替代值冒充；GDP 环比折年率为季度频率，窗口按近2季。月频序列保留统计期与公布滞后，不与日频混算。",
    },
    {
        "n": "05", "title": "中国宏观与A股映射",
        "note": "核心监测：国内信用 · 政策 · 风险偏好",
        "charts": [
            {"title": "国内信用：社融存量 / M1 / M2 同比", "ids": ["CN_SR_YOY", "CN_M1_YOY", "CN_M2_YOY"],
             "note": "WeStock 结构化宏观，单位 %，月频，含 INFO_DATE 公告日"},
            {"title": "通胀与景气（起点=100）", "ids": ["CN_PPIRM_YOY", "CN_PMI", "CN_PMI_NEW"], "rebased": True,
             "note": "PPI 为工业生产者购进价格同比，不等于出厂 PPI；PMI 新订单为扩散指数"},
            {"title": "中美利差：10Y / 2Y", "ids": ["USCN10_SPREAD", "USCN2_SPREAD"],
             "note": "共同交易日上美债收益率减中债收益率，单位 %，变化用 bp"},
            {"title": "中国国债收益率", "ids": ["CN_2Y", "CN_10Y", "USDCNH"], "rebased": True,
             "note": "USD/CNH 归一后同图比较，仅看方向"},
        ],
        "tables": [{"title": "关键读数", "ids": ["CN_SR_YOY", "CN_M1_YOY", "CN_M2_YOY", "CN_PPIRM_YOY",
                                                  "CN_PMI", "CN_PMI_NEW", "CN_10Y", "CN_2Y",
                                                  "USCN10_SPREAD", "USCN2_SPREAD", "USDCNH"]}],
        "footnote": "WeStock 结构化宏观每行带 INFO_DATE 公告日，公告日未到的统计期一律丢弃；中美交易日不对齐时按共同日期取两侧已发布值，不插值、不拼接盘中值。A股内部结构来自宿主本地日K与行业分类，当日未完成 bar 已剔除。",
    },
]

_LOCK = threading.Lock()
_DATA_DIR: Path | None = None
_ROOT_DIR: Path | None = None


def configure(data_dir: Path) -> None:
    global _DATA_DIR, _ROOT_DIR
    _ROOT_DIR = Path(data_dir)
    _DATA_DIR = _ROOT_DIR / "macro"


def _cache_path() -> Path | None:
    return _DATA_DIR / "snapshot.json" if _DATA_DIR else None


def _today() -> date:
    return date.today()


def _parse_date(raw: str) -> str | None:
    raw = (raw or "").strip()[:10]
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        return None


def _yyyymmdd(value: Any) -> str | None:
    raw = str(value or "")
    if len(raw) == 8 and raw.isdigit():
        return _parse_date(f"{raw[:4]}-{raw[4:6]}-{raw[6:]}")
    return _parse_date(raw)


def _points_from_pairs(pairs: list[tuple[str, float]], *, drop_today: bool = False) -> list[list[Any]]:
    """排序去重、拒绝未来日期; drop_today 剔除当日未完成 bar。"""
    today = _today().isoformat()
    seen: dict[str, float] = {}
    for d, v in pairs:
        if d is None or d > today or (drop_today and d == today):
            continue
        if not math.isfinite(float(v)):
            continue
        seen[d] = float(v)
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
            d = _parse_date(props.findtext("d:NEW_DATE", default="", namespaces=ns) or "")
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
        d = _yyyymmdd(r.get("EndDate"))
        v = r.get("DXY")
        if d and isinstance(v, (int, float)):
            pairs.append((d, float(v)))
    return _points_from_pairs(pairs)


def _fetch_westock_kline(code: str, *, implied: bool) -> list[list[Any]]:
    rows = _westock(["kline", code, "--period", "day", "--limit", "120"])
    pairs = []
    for r in rows or []:
        d = _parse_date(str(r.get("date", "")))
        v = r.get("last")
        if d and isinstance(v, (int, float)):
            pairs.append((d, 100.0 - float(v) if implied else float(v)))
    return _points_from_pairs(pairs, drop_today=True)


def _fetch_westock_indicator(spec: tuple) -> tuple[list[list[Any]], str | None]:
    """结构化宏观：INFO_DATE 公告日校验后再落入统计期序列。"""
    short, end_key, info_key, field, *_ = spec
    rows = _westock(["macro", "indicator", short, "--date", _today().isoformat(), "--limit", "120"])
    if isinstance(rows, dict):
        raise ValueError(str(rows.get("error") or "返回非数组"))
    today = _today().isoformat()
    pairs: list[tuple[str, float]] = []
    announced: list[str] = []
    for r in rows or []:
        d = _yyyymmdd(r.get(end_key))
        published = _yyyymmdd(r.get(info_key)) if info_key else d
        v = r.get(field)
        if not d or not published or published > today or d > today:
            continue
        if not isinstance(v, (int, float)):
            continue
        pairs.append((d, float(v)))
        announced.append(published)
    return _points_from_pairs(pairs), max(announced) if announced else None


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


def _spot_points() -> list[list[Any]]:
    spot = _fetch_spot("XAU")
    if not spot:
        return []
    price, day = spot
    return _points_from_pairs([(day, price)])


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
    for sid, (base, label, unit, freq, kind, group) in DERIVED_YOY.items():
        cat[sid] = _series_meta(sid, label, unit, freq, kind, group, "FRED 同比派生")
    for sid, (base, label, unit, freq, kind, group) in DERIVED_DIFF.items():
        cat[sid] = _series_meta(sid, label, unit, freq, kind, group, "FRED 派生")
    cat["DXY"] = _series_meta("DXY", "美元指数 DXY", "index", "daily", "pct_change", "cards", "WeStock")
    cat["XAUUSD"] = _series_meta("XAUUSD", "黄金现货 XAU/USD", "price", "daily", "pct_change", "cards", "gold-api")
    for sid, (_code, label, unit, group, kind, _imp) in WESTOCK_KLINE.items():
        cat[sid] = _series_meta(sid, label, unit, "daily", kind, group, "WeStock")
    for sid, spec in WESTOCK_INDICATOR.items():
        cat[sid] = _series_meta(sid, spec[4], spec[5], spec[6], spec[7], spec[8], "WeStock")
    for sid, (_a, _b, label) in SPREADS.items():
        cat[sid] = _series_meta(sid, label, "pct", "daily", "diff_bp", "cn_rates", "派生 (FRED × WeStock)")
    return cat


_LOOKBACK = {"daily": 20, "weekly": 4, "monthly": 3, "quarterly": 2}
_LOOKBACK_LABEL = {"daily": "近20个交易日", "weekly": "近4周", "monthly": "近3月", "quarterly": "近2季"}


def _finalize(meta: dict[str, Any], points: list[list[Any]], announce: str | None = None) -> dict[str, Any]:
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
            "stale_days": stale, "announce_date": announce}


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


def _derive(raw: dict[str, list[list[Any]]]) -> None:
    """确定性派生：12 期同比、1 期差分、跨市场利差。"""
    for sid, (base, *_rest) in DERIVED_YOY.items():
        pts = raw.get(base) or []
        raw[sid] = _points_from_pairs([(pts[i][0], (pts[i][1] / pts[i - 12][1] - 1) * 100)
                                       for i in range(12, len(pts)) if pts[i - 12][1]])
    for sid, (base, *_rest) in DERIVED_DIFF.items():
        pts = raw.get(base) or []
        raw[sid] = _points_from_pairs([(pts[i][0], pts[i][1] - pts[i - 1][1])
                                       for i in range(1, len(pts))])
    for sid, (a, b, _label) in SPREADS.items():
        left = {d: v for d, v in (raw.get(a) or [])}
        right = {d: v for d, v in (raw.get(b) or [])}
        # 只在共同交易日上计算, 不插值、不拼盘中值
        raw[sid] = _points_from_pairs([(d, left[d] - right[d]) for d in sorted(set(left) & set(right))])


def _collect() -> dict[str, Any]:
    cat = _catalog()
    raw: dict[str, list[list[Any]]] = {}
    announces: dict[str, str | None] = {}
    sources: list[dict[str, Any]] = []
    errors: list[str] = []

    def record(source_id: str, label: str, ok: bool, exc: Exception | None = None) -> None:
        msg = f"{label}: {type(exc).__name__}: {str(exc)[:160]}" if exc else None
        sources.append({"id": source_id, "label": label, "ok": ok, "error": msg})
        if msg:
            errors.append(msg)

    def run(source_id: str, label: str, fn) -> None:
        try:
            fn()
            record(source_id, label, True)
        except Exception as exc:  # 单源失败不影响其他源
            record(source_id, label, False, exc)

    # 公开 CSV 源并行取数：二期序列近 40 条，串行会把刷新拖到分钟级
    fred_ids = list(FRED_CATALOG)
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {sid: pool.submit(_fetch_fred, sid) for sid in fred_ids}
        for sid, fut in futures.items():
            try:
                raw[sid] = fut.result()
                record(f"fred:{sid}", f"FRED {sid}", True)
            except Exception as exc:
                record(f"fred:{sid}", f"FRED {sid}", False, exc)

    run("treasury", "美国财政部实际收益率曲线", lambda: raw.update(_fetch_treasury_real()))
    run("westock:dxy", "WeStock 美元指数", lambda: raw.__setitem__("DXY", _fetch_westock_dxy()))
    for sid, (code, _l, _u, _g, _k, implied) in WESTOCK_KLINE.items():
        run(f"westock:{code}", f"WeStock {code}",
            lambda s=sid, c=code, imp=implied: raw.__setitem__(s, _fetch_westock_kline(c, implied=imp)))
    for sid, spec in WESTOCK_INDICATOR.items():
        def fetch(s=sid, sp=spec) -> None:
            pts, ann = _fetch_westock_indicator(sp)
            raw[s] = pts
            announces[s] = ann
        run(f"westock:{spec[0]}:{spec[3]}", f"WeStock {spec[0]}.{spec[3]}", fetch)
    run("gold-api", "gold-api 黄金现货", lambda: raw.__setitem__("XAUUSD", _spot_points()))
    _derive(raw)

    local: dict[str, Any] = {}
    if _ROOT_DIR:
        run("local:a-share", "本地 A股内部结构", lambda: local.update(macro_local.load(_ROOT_DIR)))

    # 失败源回退到上次缓存的序列, 保留数值但标记 stale
    previous = _read_cache() or {}
    prev_series = previous.get("series") or {}
    series: dict[str, Any] = {}
    for sid, meta in cat.items():
        pts = raw.get(sid) or []
        stale = not pts
        if stale and isinstance(prev_series.get(sid), dict):
            pts = prev_series[sid].get("points") or []
        series[sid] = _finalize(meta, pts, announces.get(sid))
        series[sid]["stale"] = stale

    # 现货快照是盘中值, 不参与 as_of; as_of 取已确认日序列的最新发布日期
    dates = [s["last_date"] for sid, s in series.items() if s["last_date"] and sid != "XAUUSD"]
    as_of = max(dates) if dates else _today().isoformat()
    return {
        "as_of": as_of,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "groups": GROUPS, "cards": _build_cards(series), "series": series,
        "modules": MODULES, "local": local or previous.get("local") or {},
        "status": {"sources": sources, "errors": errors,
                   "note": "各序列保留自己的发布日期；结构化宏观校验 INFO_DATE 公告日，当日未完成 bar 已剔除；缺数据不插值。",
                   "series_count": len(series)},
    }


_STATE_LOCK = threading.Lock()
_refresh_active = False


def refresh_status() -> bool:
    """后台刷新是否进行中 (供 /status 轻量轮询)。"""
    with _STATE_LOCK:
        return _refresh_active


def _start_background_refresh() -> None:
    """stale-while-revalidate: 立即返回旧快照, 后台单线程刷新落盘。"""
    global _refresh_active
    with _STATE_LOCK:
        if _refresh_active:
            return
        _refresh_active = True

    def work() -> None:
        global _refresh_active
        try:
            with _LOCK:
                snap = _collect()
                snap["_ts"] = time.time()
                _write_cache(snap)
        except Exception:  # 后台刷新失败不影响已落盘快照, 下次请求会再试
            pass
        finally:
            with _STATE_LOCK:
                _refresh_active = False

    threading.Thread(target=work, daemon=True, name="macro-snapshot-refresh").start()


def load_snapshot(force: bool = False) -> dict[str, Any]:
    """读落盘快照; 过期时立即返回旧数据并触发后台刷新, 只有 force 才同步等取数。"""
    if force:
        with _LOCK:
            snap = _collect()
            snap["_ts"] = time.time()
            _write_cache(snap)
            return _public(snap)

    # 命中缓存路径不取 _LOCK: 后台刷新持有 _LOCK 期间也不能阻塞页面打开。
    cached = _read_cache()
    if cached and cached.get("modules"):
        age = time.time() - (cached.get("_ts") or 0)
        if age >= CACHE_TTL:
            _start_background_refresh()
        return _public(cached)

    # 首次安装/缓存损坏: 必须同步取一次, 双重检查避免并发重复取数。
    with _LOCK:
        cached = _read_cache()
        if cached and cached.get("modules"):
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


def ai_config_path() -> Path | None:
    """扩展自身的 AI 解读配置（备用模型链 / 单模型超时），不改宿主 secrets.json。"""
    p = _cache_path()
    return p.with_name("ai_config.json") if p else None
