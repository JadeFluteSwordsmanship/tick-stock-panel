"""ML 因子合成研究 — 用因子库成员拟合未来收益, 输出可注册的单因子。

设计红线 (金融数据 fail-closed):
- 标签只用未来价格: T+1 开盘买入、T+1+holding_days 开盘卖出, 与回测
  entry_fill=open_t+1 的口径一致。绝不使用同期或过去收益做标签。
- purged walk-forward: 训练样本中标签窗口与 OOS 区间重叠的全部剔除,
  再额外 embargo 若干交易日; OOS 区间连续且互不重叠。
- 每个 fold 单独保存模型。历史面板物化时按交易日路由到 **当时** 生效的
  fold 模型, 不在任何 OOS 区间的交易日一律输出 null。用最新模型回打历史
  会造成前视, 这里从数据结构上杜绝。
- 模型文件缺失 / 成员列缺失 / 依赖不可用 → 该部分为 null 或直接拒绝,
  不猜值、不静默降级。

模型二进制不进 git (机器相关、体积大); 因子定义在 custom_factors/ 中同步,
跨机器迁移后需重新运行合成才能产出打分。
"""
from __future__ import annotations

import json
import logging
import math
from dataclasses import asdict, dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import numpy as np
import polars as pl

from app.config import settings

logger = logging.getLogger(__name__)

SYNTHESIS_DIR = "user_data/factor_synthesis"
MODELS_SUBDIR = "models"
MAX_MEMBERS = 8
MIN_MEMBERS = 2
MODEL_TYPES: tuple[str, ...] = ("ridge", "boosting")
DEFAULT_HOLDING_DAYS = 5
# 默认窗口按「本地常见 1 年历史 (~250 交易日) 也能跑出 3 折」选取:
# purge = 5+1+1 = 7, first_oos = 127, label_last ≈ 240 → 127/167/207 三折。
# 250/60 的窗口要 ~400+ 交易日才有第一折, 用户刚同步完一年数据会直接零折失败。
DEFAULT_TRAIN_WINDOW = 120
DEFAULT_OOS_WINDOW = 40
DEFAULT_EMBARGO = 1


@dataclass(frozen=True)
class SynthesisConfig:
    members: tuple[str, ...]
    model: Literal["ridge", "boosting"] = "ridge"
    holding_days: int = DEFAULT_HOLDING_DAYS
    train_window: int = DEFAULT_TRAIN_WINDOW
    oos_window: int = DEFAULT_OOS_WINDOW
    embargo: int = DEFAULT_EMBARGO
    ridge_alpha: float = 10.0
    lgbm_trees: int = 200
    lgbm_leaves: int = 15
    lgbm_lr: float = 0.05
    expanding: bool = True
    lookback_days: int = 900

    def validate(self) -> None:
        if not MIN_MEMBERS <= len(self.members) <= MAX_MEMBERS:
            raise ValueError(f"成员因子必须是 {MIN_MEMBERS}~{MAX_MEMBERS} 个")
        if len(set(self.members)) != len(self.members):
            raise ValueError("成员因子不能重复")
        if self.model not in MODEL_TYPES:
            raise ValueError(f"未知模型: {self.model}")
        for name, value in (
            ("holding_days", self.holding_days),
            ("train_window", self.train_window),
            ("oos_window", self.oos_window),
            ("embargo", self.embargo),
            ("lgbm_trees", self.lgbm_trees),
            ("lgbm_leaves", self.lgbm_leaves),
            ("lookback_days", self.lookback_days),
        ):
            if value < 1:
                raise ValueError(f"{name} 必须为正整数")
        if self.holding_days > 60 or self.train_window < 60:
            raise ValueError("holding_days 不能大于 60, train_window 不能小于 60")
        if self.lookback_days < self.train_window + self.holding_days + 60:
            raise ValueError("lookback_days 不足以覆盖一个训练窗口")
        if not math.isfinite(self.ridge_alpha) or self.ridge_alpha <= 0:
            raise ValueError("ridge_alpha 必须为正数")
        if not 0 < self.lgbm_lr <= 1:
            raise ValueError("lgbm_lr 必须在 (0, 1] 内")

    @property
    def purge(self) -> int:
        """标签窗口 (holding_days+1) + embargo, 训练尾部必须剔除的根数。"""
        return self.holding_days + 1 + self.embargo


@dataclass(frozen=True)
class FoldPlan:
    index: int
    train_start: str
    train_end: str
    oos_start: str
    oos_end: str
    model_file: str


def synthesis_root(data_dir: Path | None = None) -> Path:
    root = Path(data_dir or settings.data_dir) / SYNTHESIS_DIR
    root.mkdir(parents=True, exist_ok=True)
    return root


def bundle_path(root: Path, factor_id: str) -> Path:
    return root / f"{factor_id}.json"


def model_dir(root: Path) -> Path:
    path = root / MODELS_SUBDIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_bundle(root: Path, factor_id: str) -> dict[str, Any] | None:
    path = bundle_path(root, factor_id)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) and payload.get("id") == factor_id else None


def save_bundle(root: Path, bundle: dict[str, Any]) -> None:
    path = bundle_path(root, str(bundle["id"]))
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    temporary.replace(path)


def plan_folds(dates: list[str], config: SynthesisConfig) -> list[FoldPlan]:
    """按交易日索引规划 purged walk-forward; 纯函数, 便于离线校验无泄漏。

    fold k 的 OOS = dates[oos_start : oos_end+1], 连续且不重叠。
    训练尾部截止到 oos_start - 1 - purge, 保证最后一个训练样本的标签窗口
    (i+1 .. i+1+holding_days) 完全落在 OOS 之前。
    """
    config.validate()
    n = len(dates)
    # 标签需要 shift(-(1+holding_days)), 末尾这些日期没有标签。
    label_last = n - 1 - (1 + config.holding_days)
    first_oos = config.train_window + config.purge
    folds: list[FoldPlan] = []
    index = 0
    while first_oos <= label_last:
        oos_end = min(first_oos + config.oos_window - 1, label_last)
        train_end_i = first_oos - 1 - config.purge
        train_start_i = 0 if config.expanding else max(0, train_end_i - config.train_window + 1)
        if train_end_i - train_start_i + 1 < 60:
            break
        folds.append(FoldPlan(
            index=index,
            train_start=dates[train_start_i],
            train_end=dates[train_end_i],
            oos_start=dates[first_oos],
            oos_end=dates[oos_end],
            model_file=f"{MODELS_SUBDIR}/%s__v%s__fold%02d.joblib" % ("__FID__", "__VER__", index),
        ))
        index += 1
        first_oos = oos_end + 1
    return folds


def _rank_average(values: np.ndarray) -> np.ndarray:
    """平均名次 (并列取均值), 从 1 开始; 不依赖 scipy/pandas。"""
    order = np.argsort(values, kind="mergesort")
    sorted_values = values[order]
    ranks = np.empty(len(values), dtype=np.float64)
    start = 0
    while start < len(values):
        stop = start + 1
        while stop < len(values) and sorted_values[stop] == sorted_values[start]:
            stop += 1
        ranks[order[start:stop]] = (start + stop - 1) / 2.0 + 1.0
        start = stop
    return ranks


def daily_rank_ic(dates: np.ndarray, prediction: np.ndarray, label: np.ndarray) -> list[float]:
    """逐交易日截面 Spearman RankIC。样本不足或方差为零的日期跳过。"""
    ics: list[float] = []
    for day in np.unique(dates):
        mask = (dates == day) & np.isfinite(prediction) & np.isfinite(label)
        if int(mask.sum()) < 5:
            continue
        pred_rank = _rank_average(prediction[mask].astype(np.float64))
        label_rank = _rank_average(label[mask].astype(np.float64))
        if pred_rank.std() == 0 or label_rank.std() == 0:
            continue
        value = float(np.corrcoef(pred_rank, label_rank)[0, 1])
        if math.isfinite(value):
            ics.append(value)
    return ics


def _ic_summary(ics: list[float]) -> dict[str, float | int]:
    if not ics:
        return {"ic_mean": 0.0, "ic_std": 0.0, "ir": 0.0, "ic_win_rate": 0.0, "n_dates": 0}
    array = np.asarray(ics, dtype=np.float64)
    mean = float(array.mean())
    std = float(array.std(ddof=1)) if len(array) > 1 else 0.0
    return {
        "ic_mean": round(mean, 6),
        "ic_std": round(std, 6),
        "ir": round(mean / std, 6) if std > 0 else 0.0,
        "ic_win_rate": round(float((array > 0).mean()), 6),
        "n_dates": len(ics),
    }


def _rank_feature_expr(column: pl.Expr, position: int, prefix: str) -> pl.Expr:
    """成员因子 → 当日截面平均名次百分位; 训练与推理必须共用这一段表达式。

    分母是「非空且有限」的当日样本数, 与 numerator 的掩码一致; 缺失/非有限
    统一填 0.5 (截面中位)。任何一侧单独改口径都会造成训练-推理特征漂移。
    """
    valid = column.is_not_null() & column.is_finite()
    count = valid.cast(pl.Int64).sum().over("date")
    return (
        pl.when(valid)
        .then(column.rank(method="average").over("date") / count)
        .otherwise(None)
        .fill_null(0.5)
        .alias(f"{prefix}{position}")
    )


def build_training_frame(panel: pl.DataFrame, config: SynthesisConfig) -> pl.DataFrame:
    """成员因子 → 逐日截面百分位特征 + 与次日开盘成交对齐的未来收益标签。"""
    required = {"symbol", "date", "open", *config.members}
    missing = sorted(required - set(panel.columns))
    if missing:
        raise ValueError(f"面板缺少列: {missing}")
    frame = panel.sort(["symbol", "date"]).select(
        ["symbol", "date", "open", *config.members]
    )
    exit_shift = -(1 + config.holding_days)
    frame = frame.with_columns([
        pl.col("open").shift(-1).over("symbol").alias("__entry"),
        pl.col("open").shift(exit_shift).over("symbol").alias("__exit"),
    ])
    frame = frame.with_columns(
        pl.when(pl.col("__entry").is_not_null() & (pl.col("__entry") > 0)
                & pl.col("__exit").is_not_null())
        .then(pl.col("__exit") / pl.col("__entry") - 1.0)
        .otherwise(None)
        .alias("__label")
    )
    frame = frame.with_columns([
        _rank_feature_expr(pl.col(member), position, "__f")
        for position, member in enumerate(config.members)
    ])
    frame = frame.with_columns(
        (pl.sum_horizontal([f"__f{i}" for i in range(len(config.members))])
         / len(config.members)).alias("__baseline")
    )
    return frame


def model_implementation(model: str) -> str:
    """返回当前环境实际会用的 boosting 后端, 供前端如实展示。"""
    if model == "ridge":
        return "sklearn.Ridge"
    try:
        import lightgbm  # noqa: F401 — 仅探测可用性
    except Exception:  # noqa: BLE001 — 无 libomp 时静默降级
        return "sklearn.HistGradientBoostingRegressor"
    return "lightgbm.LGBMRegressor"


def _make_model(config: SynthesisConfig):
    if config.model == "ridge":
        from sklearn.linear_model import Ridge
        return Ridge(alpha=config.ridge_alpha)
    try:
        from lightgbm import LGBMRegressor
    except Exception:  # noqa: BLE001 — macOS 无系统 libomp, 用 sklearn 等价 boosting
        from sklearn.ensemble import HistGradientBoostingRegressor
        return HistGradientBoostingRegressor(
            max_iter=config.lgbm_trees,
            max_leaf_nodes=config.lgbm_leaves,
            learning_rate=config.lgbm_lr,
            min_samples_leaf=50,
            l2_regularization=1.0,
            early_stopping=False,
            random_state=0,
        )
    return LGBMRegressor(
        n_estimators=config.lgbm_trees,
        num_leaves=config.lgbm_leaves,
        learning_rate=config.lgbm_lr,
        min_child_samples=50,
        subsample=0.9,
        subsample_freq=1,
        colsample_bytree=0.9,
        reg_lambda=1.0,
        n_jobs=2,
        verbose=-1,
    )


@lru_cache(maxsize=64)
def _load_model(path: str, mtime_ns: int):  # mtime_ns 只作缓存键, 避免模型覆盖后命中旧对象
    import joblib
    return joblib.load(path)


def train_synthesis(
    panel: pl.DataFrame,
    config: SynthesisConfig,
    *,
    factor_id: str,
    label: str,
    version: int,
    root: Path,
    progress: Any = None,
) -> dict[str, Any]:
    """训练全部 fold, 落盘模型与 bundle, 返回 OOS 评估汇总。"""
    config.validate()
    frame = build_training_frame(panel, config)
    dates_np = frame["date"].cast(pl.Utf8).to_numpy()
    unique_dates = sorted(set(dates_np.tolist()))
    if len(unique_dates) < config.train_window + config.purge + config.holding_days + 20:
        raise ValueError(
            f"本地可用交易日只有 {len(unique_dates)} 个 "
            f"({unique_dates[0]} ~ {unique_dates[-1]}), "
            f"不足以支撑 train_window={config.train_window} + purge={config.purge} 的 walk-forward。"
            "请减小 train_window, 或先在数据页同步更长的历史日 K (建议 ≥ 2 年); "
            "单纯增大 lookback_days 不会凭空产生本地没有的历史数据。"
        )
    folds = plan_folds(unique_dates, config)
    if not folds:
        raise ValueError("没有可用的 walk-forward fold, 请减小 train_window")

    features = [f"__f{i}" for i in range(len(config.members))]
    features_np = frame.select(features).to_numpy().astype(np.float64)
    baseline_np = frame["__baseline"].to_numpy().astype(np.float64)
    label_np = frame["__label"].to_numpy().astype(np.float64)
    label_np[~np.isfinite(label_np)] = np.nan
    all_dates = np.asarray(dates_np, dtype=object)

    models_path = model_dir(root)
    results: list[dict[str, Any]] = []
    all_ic: list[float] = []
    all_baseline_ic: list[float] = []
    for fold in folds:
        train_mask = (all_dates >= fold.train_start) & (all_dates <= fold.train_end)
        train_mask &= np.isfinite(label_np) & np.isfinite(features_np).all(axis=1)
        oos_mask = (all_dates >= fold.oos_start) & (all_dates <= fold.oos_end)
        oos_mask &= np.isfinite(label_np) & np.isfinite(features_np).all(axis=1)
        train_rows, oos_rows = int(train_mask.sum()), int(oos_mask.sum())
        if train_rows < 100 or oos_rows < 20:
            logger.warning("synthesis fold %d 样本不足, 跳过", fold.index)
            continue
        model = _make_model(config)
        model.fit(features_np[train_mask], label_np[train_mask])
        filename = f"{factor_id}__v{version}__fold{fold.index:02d}.joblib"
        target = models_path / filename
        import joblib
        joblib.dump(model, target)
        prediction = np.asarray(model.predict(features_np[oos_mask]), dtype=np.float64)
        oos_dates = all_dates[oos_mask]
        ic_list = daily_rank_ic(oos_dates, prediction, label_np[oos_mask])
        base_list = daily_rank_ic(oos_dates, baseline_np[oos_mask], label_np[oos_mask])
        all_ic.extend(ic_list)
        all_baseline_ic.extend(base_list)
        results.append({
            **asdict(fold),
            "model_file": f"{MODELS_SUBDIR}/{filename}",
            "train_rows": train_rows,
            "oos_rows": oos_rows,
            "ic_mean": round(float(np.mean(ic_list)), 6) if ic_list else None,
            "baseline_ic_mean": round(float(np.mean(base_list)), 6) if base_list else None,
        })
        if progress is not None:
            progress(len(results), len(folds), f"fold {fold.index + 1}/{len(folds)}")

    if not results:
        raise ValueError("所有 fold 均样本不足, 合成失败")
    metrics = {
        "synthesis": _ic_summary(all_ic),
        "baseline": _ic_summary(all_baseline_ic),
        "n_folds": len(results),
        "n_oos_rows": sum(int(row["oos_rows"]) for row in results),
    }
    metrics["ic_lift"] = round(
        float(metrics["synthesis"]["ic_mean"]) - float(metrics["baseline"]["ic_mean"]), 6
    )
    bundle = {
        "id": factor_id,
        "version": version,
        "label": label,
        "model": config.model,
        "model_impl": model_implementation(config.model),
        "members": list(config.members),
        "config": asdict(config),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "date_range": {"start": unique_dates[0], "end": unique_dates[-1]},
        "folds": results,
        "metrics": metrics,
    }
    # 覆盖旧版本 bundle 前清理其 fold 模型, 避免反复重训堆积孤儿 joblib。
    # 只删旧 bundle 明确登记且位于 models/ 下的文件, 不碰当前版本产物。
    previous = load_bundle(root, factor_id)
    if previous is not None and int(previous.get("version", 0)) != version:
        for old_fold in previous.get("folds", []):
            old_target = root / str(old_fold.get("model_file", ""))
            if old_target.parent == models_path:
                old_target.unlink(missing_ok=True)
    save_bundle(root, bundle)
    return bundle


def materialize_synthesis_factor(
    frame: pl.DataFrame,
    spec: Any,
    *,
    data_dir: Path | None = None,
) -> pl.Series | None:
    """按 fold 的 OOS 区间路由模型, 产出该合成因子的历史面板列。

    不在任何 OOS 区间的行输出 null (预热期 / embargo / 模型缺失), 绝不
    用后续训练出的模型回打历史。
    """
    root = synthesis_root(data_dir)
    bundle = load_bundle(root, str(spec.id))
    if bundle is None:
        logger.warning("synthesis bundle 缺失, 因子 %s 物化失败", spec.id)
        return None
    members = [name for name, _ in getattr(spec, "components", ())]
    if not members:
        members = [str(item) for item in bundle.get("members", [])]
    if any(name not in frame.columns for name in members):
        logger.warning("synthesis 因子 %s 成员列缺失, 物化失败", spec.id)
        return None
    # 与 build_training_frame 共用同一组特征表达式, 避免训练/推理口径漂移。
    features = frame.with_columns([
        _rank_feature_expr(pl.col(name), i, "__syn_f")
        for i, name in enumerate(members)
    ]).select([f"__syn_f{i}" for i in range(len(members))]).to_numpy().astype(np.float64)
    dates = frame["date"].cast(pl.Utf8).to_numpy()
    values = np.full(frame.height, np.nan, dtype=np.float64)
    for fold in bundle.get("folds", []):
        mask = (dates >= str(fold["oos_start"])) & (dates <= str(fold["oos_end"]))
        if not bool(mask.any()):
            continue
        target = root / str(fold["model_file"])
        if not target.exists():
            logger.warning("synthesis fold 模型缺失: %s", target)
            continue
        try:
            model = _load_model(str(target), target.stat().st_mtime_ns)
        except Exception as exc:  # noqa: BLE001 — 单个模型损坏只影响该 fold
            logger.warning("synthesis 模型加载失败 %s: %s", target, exc)
            continue
        try:
            prediction = np.asarray(model.predict(features[mask]), dtype=np.float64)
        except Exception as exc:  # noqa: BLE001
            logger.warning("synthesis 推理失败 %s: %s", target, exc)
            continue
        values[mask] = prediction
    return pl.Series(str(spec.id), values, dtype=pl.Float64).fill_nan(None)


def today_cn() -> date:
    from app.market_time import cn_today
    return cn_today()
