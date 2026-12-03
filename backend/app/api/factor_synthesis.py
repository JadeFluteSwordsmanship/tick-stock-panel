"""因子合成研究 API — 训练任务、模型版本与合成因子注册。"""
from __future__ import annotations

import logging
import threading
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.config import settings
from app.factors.store import COMPOSITE_ID_PATTERN
from app.services import factor_synthesis as synth

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/factor-synthesis", tags=["factor-synthesis"])

_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()


class SynthesisRunRequest(BaseModel):
    id: str | None = Field(default=None, max_length=48)
    label: str = Field(..., min_length=1, max_length=32)
    members: list[str] = Field(..., min_length=synth.MIN_MEMBERS, max_length=synth.MAX_MEMBERS)
    model: Literal["ridge", "boosting"] = "ridge"
    holding_days: int = Field(default=5, ge=1, le=60)
    train_window: int = Field(default=synth.DEFAULT_TRAIN_WINDOW, ge=60, le=2000)
    oos_window: int = Field(default=synth.DEFAULT_OOS_WINDOW, ge=10, le=500)
    embargo: int = Field(default=1, ge=0, le=30)
    ridge_alpha: float = Field(default=10.0, gt=0, le=1e6)
    lgbm_trees: int = Field(default=200, ge=10, le=2000)
    lgbm_leaves: int = Field(default=15, ge=2, le=255)
    lgbm_lr: float = Field(default=0.05, gt=0, le=1)
    expanding: bool = True
    lookback_days: int = Field(default=900, ge=300, le=3000)


def _config_from(req: SynthesisRunRequest) -> synth.SynthesisConfig:
    return synth.SynthesisConfig(
        members=tuple(req.members),
        model=req.model,
        holding_days=req.holding_days,
        train_window=req.train_window,
        oos_window=req.oos_window,
        embargo=req.embargo,
        ridge_alpha=req.ridge_alpha,
        lgbm_trees=req.lgbm_trees,
        lgbm_leaves=req.lgbm_leaves,
        lgbm_lr=req.lgbm_lr,
        expanding=req.expanding,
        lookback_days=req.lookback_days,
    )


def _bundle_summary(bundle: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    """列表/结果共用的摘要; 顺带报告本机模型文件是否齐全 (跨机迁移后为 0)。"""
    base = root or synth.synthesis_root()
    folds = bundle.get("folds", [])
    available = sum(
        1 for fold in folds
        if (base / str(fold.get("model_file", ""))).parent == base / synth.MODELS_SUBDIR
        and (base / str(fold.get("model_file", ""))).exists()
    )
    return {
        "id": bundle.get("id"),
        "label": bundle.get("label"),
        "model": bundle.get("model"),
        "model_impl": bundle.get("model_impl"),
        "members": bundle.get("members"),
        "version": bundle.get("version"),
        "created_at": bundle.get("created_at"),
        "date_range": bundle.get("date_range"),
        "metrics": bundle.get("metrics"),
        "n_folds": len(folds),
        "models_available": available,
        "models_total": len(folds),
    }


def _factor_definition(bundle: dict[str, Any], version: int) -> dict[str, Any]:
    metrics = bundle.get("metrics", {})
    ic = float(metrics.get("synthesis", {}).get("ic_mean", 0.0) or 0.0)
    direction = "high" if ic >= 0 else "low"
    now = bundle.get("created_at", "")
    return {
        "id": str(bundle["id"]),
        "kind": "synthesis",
        "version": version,
        "label": str(bundle["label"])[:32],
        "group": "合成因子",
        "members": list(bundle.get("members", [])),
        "model": str(bundle.get("model", "ridge")),
        "description": (
            f"ML 合成单因子: {bundle.get('model_impl', '')}, "
            f"purged walk-forward + OOS 打分物化。OOS RankIC {ic:+.4f}, "
            f"{metrics.get('n_folds', 0)} 折。方向按 OOS IC 符号自动设为 {direction}; "
            "模型文件按机器本地保存, 迁移后需重新运行合成。"
        )[:500],
        "direction": direction,
        "status": "draft",
        "archived": False,
        "created_at": now,
        "updated_at": now,
    }


def _register_factor(bundle: dict[str, Any]) -> dict[str, Any]:
    from app.factors.registry import get_factor, register_factor
    from app.factors.store import save_one, to_spec

    factor_id = str(bundle["id"])
    existing = get_factor(factor_id)
    if existing is not None and existing.kind != "synthesis":
        raise ValueError(f"因子 {factor_id} 已存在且不是合成因子, 拒绝覆盖")
    # 版本以 bundle 为单一来源: 跨机迁移时定义文件随私有 data 仓库同步但
    # bundle/模型不同步, 用 existing.version+1 会让定义与 bundle 版本号错开。
    version = int(bundle.get("version", 1))
    definition = _factor_definition(bundle, version)
    spec = to_spec(definition)
    save_one(Path(settings.data_dir), definition)
    register_factor(spec)
    return {"id": factor_id, "version": version, "ok": True}


def _load_panel(engine: Any, members: list[str], lookback_days: int):
    from app.backtest.factor import FactorBacktestService, FactorBatchConfig
    from app.market_time import cn_today

    today = cn_today()
    config = FactorBatchConfig(
        factor_names=members,
        symbols=None,
        start=today,
        end=today,
        asset_type="stock",
    )
    return FactorBacktestService(engine)._load_factor_panel(
        config, members, warmup_bars=lookback_days
    )


def _execute(job_id: str, engine: Any, req: SynthesisRunRequest) -> None:
    def set_state(**patch: Any) -> None:
        with _JOBS_LOCK:
            _JOBS[job_id].update(patch)

    def progress(done: int, total: int, message: str) -> None:
        set_state(progress=round(100 * done / max(total, 1)), message=message)

    try:
        config = _config_from(req)
        config.validate()
        from app.factors.dsl import BASE_COLUMNS
        from app.factors.registry import get_factor

        unknown = [
            name for name in config.members
            if get_factor(name) is None and name not in BASE_COLUMNS
        ]
        if unknown:
            raise ValueError(f"未知成员因子: {unknown}")

        set_state(status="loading", message="加载因子面板", progress=5)
        panel = _load_panel(engine, list(config.members), config.lookback_days)
        if panel.is_empty():
            raise ValueError("本地因子面板为空, 请先在数据页同步日 K 并完成指标计算")

        factor_id = (req.id or "").strip() or f"cf_ml_{uuid.uuid4().hex[:8]}"
        if not COMPOSITE_ID_PATTERN.match(factor_id):
            raise ValueError(f"id 必须匹配 {COMPOSITE_ID_PATTERN.pattern}")
        root = synth.synthesis_root()
        existing_bundle = synth.load_bundle(root, factor_id)
        version = int(existing_bundle.get("version", 0)) + 1 if existing_bundle else 1

        set_state(status="training", message="walk-forward 训练", progress=15)
        bundle = synth.train_synthesis(
            panel,
            config,
            factor_id=factor_id,
            label=req.label,
            version=version,
            root=root,
            progress=progress,
        )
        registered = _register_factor(bundle)
        set_state(
            status="done",
            progress=100,
            message="完成",
            result={**_bundle_summary(bundle, root), "registered": registered},
        )
    except Exception as exc:  # 后台任务统一转成可读错误
        logger.exception("factor synthesis job %s failed", job_id)
        set_state(status="error", message=str(exc), error=str(exc))


@router.post("/run")
def run_synthesis(req: SynthesisRunRequest, request: Request) -> dict:
    """启动一次 walk-forward 合成训练; 返回 job_id 供轮询。"""
    from app.api.backtest import _get_engine

    engine = _get_engine(request)
    with _JOBS_LOCK:
        pending = sum(
            1 for job in _JOBS.values() if job.get("status") in ("queued", "loading", "training")
        )
        if pending:
            raise HTTPException(status_code=409, detail="已有合成任务在运行, 请等待完成")
    job_id = uuid.uuid4().hex
    with _JOBS_LOCK:
        _JOBS[job_id] = {
            "id": job_id, "status": "queued", "progress": 0,
            "message": "排队中", "result": None, "error": None,
        }
    thread = threading.Thread(
        target=_execute, args=(job_id, engine, req), daemon=True,
        name=f"factor-synthesis-{job_id[:8]}",
    )
    thread.start()
    return {"job_id": job_id, "status": "queued"}


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        return dict(job) if job is not None else {"id": job_id, "status": "not_found"}


@router.get("/runs")
def list_runs() -> dict:
    root = synth.synthesis_root()
    bundles = []
    for path in sorted(root.glob("cf_*.json")):
        bundle = synth.load_bundle(root, path.stem)
        if bundle is not None:
            bundles.append(_bundle_summary(bundle, root))
    return {"runs": bundles}


@router.get("/runs/{factor_id}")
def get_run(factor_id: str) -> dict:
    if not COMPOSITE_ID_PATTERN.match(factor_id):
        raise HTTPException(status_code=400, detail="非法因子 id")
    bundle = synth.load_bundle(synth.synthesis_root(), factor_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="合成记录不存在")
    return bundle


@router.delete("/runs/{factor_id}")
def delete_run(factor_id: str, force: bool = Query(default=False)) -> dict:
    """删除合成记录、fold 模型与注册定义; 被策略/复合因子引用时先拒绝。"""
    from app.api.factors import _find_references
    from app.factors.registry import get_factor, unregister_factor
    from app.factors.store import delete_one

    if not COMPOSITE_ID_PATTERN.match(factor_id):
        raise HTTPException(status_code=400, detail="非法因子 id")
    data_dir = Path(settings.data_dir)
    references = _find_references(data_dir, factor_id)
    if references and not force:
        raise HTTPException(
            status_code=409,
            detail={"message": "该合成因子仍有引用, 拒绝删除 (可带 force=true 强制)", "references": references},
        )
    root = synth.synthesis_root()
    bundle = synth.load_bundle(root, factor_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="合成记录不存在")
    for fold in bundle.get("folds", []):
        target = root / str(fold.get("model_file", ""))
        if target.parent == root / synth.MODELS_SUBDIR:
            target.unlink(missing_ok=True)
    synth.bundle_path(root, factor_id).unlink(missing_ok=True)
    delete_one(data_dir, factor_id)
    if get_factor(factor_id) is not None:
        unregister_factor(factor_id)
    return {"ok": True, "id": factor_id, "removed_references": references}
