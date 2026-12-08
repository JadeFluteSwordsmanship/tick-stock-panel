"""A股内部结构 — 只读宿主本地 parquet，不写核心数据、不伪装 Provider dataset。

口径: 当日未完成 bar 一律剔除 (as_of 取最近已收盘日期); 成交额用个股 amount
求和换算亿元; 行业强弱用同花顺行业分类 + 近 20 交易日首尾收盘价等权收益,
成分少于 5 只的行业不参与排名, 避免小样本噪声。
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import polars as pl

INDEX_LABELS = {
    "000001.SH": "上证综指",
    "399001.SZ": "深证成指",
    "399006.SZ": "创业板指",
    "000688.SH": "科创50",
}
MISSING = [
    "融资余额：本地无两融历史表，未接入（不以其他指标冒充）",
    "沪深300 (000300.SH)：本地指数池未包含，未接入",
]


def _read_glob(root: Path, name: str, columns: list[str]) -> pl.DataFrame | None:
    pattern = str(root / name / "date=*" / "part.parquet")
    try:
        # 部分历史分区多一列 quote_ts；用 scan 的 extra_columns 忽略后按列投影
        return pl.scan_parquet(pattern, extra_columns="ignore").select(columns).collect()
    except (OSError, ValueError, pl.exceptions.PolarsError):
        return None


def load(root: Path) -> dict[str, Any]:
    today = date.today().isoformat()
    out: dict[str, Any] = {"as_of": None, "indices": [], "amount": {"points": [], "last": None},
                           "sectors": {"leaders": [], "laggards": [], "count": 0}, "missing": MISSING}

    idx = _read_glob(root, "kline_index_daily", ["symbol", "date", "close"])
    if idx is not None and len(idx):
        dates = sorted(d.strftime("%Y-%m-%d") for d in idx["date"].unique().to_list())
        dates = [d for d in dates if d < today]
        if dates:
            out["as_of"] = dates[-1]
            keep = set(dates[-120:])
            for symbol, label in INDEX_LABELS.items():
                sub = (idx.filter(pl.col("symbol") == symbol)
                       .sort("date").with_columns(pl.col("date").cast(pl.Utf8).alias("d"))
                       .filter(pl.col("d").is_in(keep)))
                pts = [[r["d"], float(r["close"])] for r in sub.iter_rows(named=True)]
                if len(pts) < 2:
                    continue
                n = 20
                delta = (pts[-1][1] / pts[-1 - n][1] - 1) * 100 if len(pts) > n else None
                out["indices"].append({"id": symbol, "label": label, "points": pts,
                                       "last": pts[-1][1], "delta": delta})

    daily = _read_glob(root, "kline_daily", ["symbol", "date", "close", "amount"])
    if daily is not None and len(daily):
        daily = daily.with_columns(pl.col("date").cast(pl.Utf8).alias("d")).filter(pl.col("d") < today)
        if len(daily):
            agg = (daily.group_by("d").agg(pl.col("amount").sum().alias("amount"))
                   .sort("d").tail(120))
            pts = [[r["d"], round(float(r["amount"]) / 1e8, 2)] for r in agg.iter_rows(named=True)]
            out["amount"] = {"points": pts, "last": pts[-1][1] if pts else None}
            out["as_of"] = out["as_of"] or (pts[-1][0] if pts else None)

            # 行业相对强弱：20 交易日首尾收盘价，剔除停牌/缺失
            dates = sorted(daily["d"].unique().to_list())
            if len(dates) >= 21:
                d0, d1 = dates[-21], dates[-1]
                first = (daily.filter(pl.col("d") == d0)
                         .select(["symbol", pl.col("close").alias("c0")]))
                last = (daily.filter(pl.col("d") == d1)
                        .select(["symbol", pl.col("close").alias("c1")]))
                frame = first.join(last, on="symbol", how="inner").filter(
                    (pl.col("c0") > 0) & (pl.col("c1") > 0))
                hy = _industry_map(root)
                if hy is not None and len(frame):
                    frame = frame.join(hy, on="symbol", how="inner").with_columns(
                        ((pl.col("c1") / pl.col("c0") - 1) * 100).alias("ret"))
                    ranked = (frame.group_by("industry")
                              .agg([pl.len().alias("n"), pl.col("ret").mean().alias("ret")])
                              .filter(pl.col("n") >= 5).sort("ret", descending=True))
                    rows = [{"name": str(r["industry"]), "ret": round(float(r["ret"]), 2),
                             "n": int(r["n"])} for r in ranked.iter_rows(named=True)]
                    out["sectors"] = {"leaders": rows[:6], "laggards": list(reversed(rows[-6:])),
                                      "count": len(rows), "window": f"{d0} ~ {d1}"}
    return out


def _industry_map(root: Path) -> pl.DataFrame | None:
    p = root / "ext_data" / "ext_hy_ths" / "part.parquet"
    if not p.exists():
        return None
    try:
        df = pl.read_parquet(p, columns=["symbol", "所属同花顺行业"])
    except (OSError, ValueError, pl.exceptions.PolarsError):
        return None
    return (df.with_columns(pl.col("所属同花顺行业").str.split("-").list.first().alias("industry"))
            .select(["symbol", "industry"]).unique(subset=["symbol"], keep="first"))
