"""ETF 研究数据 API — 纳指 ETF 溢折率历史回补/状态。

策略源码不允许直接调用 WeStock CLI, 也不伪装核心 Provider dataset; 溢折率作为
独立研究扩展表落盘 (data/ext_data/etf_premium/timeseries), 由策略经白名单模块
app.strategy.market_data.get_ext_timeseries 只读消费。
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.market_time import cn_today
from app.plugins.westock.client import cli_availability
from app.services import etf_premium

router = APIRouter(prefix="/api/etf-research", tags=["etf-research"])


class PremiumSyncRequest(BaseModel):
    start: date | None = None
    end: date | None = Field(default=None, description="截止日期, 不传为今天; 未来日期会被拒绝")


def _data_dir(request: Request):
    return request.app.state.repo.store.data_dir


@router.get("/premium/status")
def premium_status(request: Request):
    ok, reason = cli_availability()
    return {"available": ok, "reason": reason, **etf_premium.premium_status(_data_dir(request))}


@router.post("/premium/sync")
def premium_sync(req: PremiumSyncRequest, request: Request):
    ok, reason = cli_availability()
    if not ok:
        raise HTTPException(status_code=503, detail=reason)
    today = cn_today()
    if req.start and req.start > today:
        raise HTTPException(status_code=400, detail="start 不能是未来日期")
    if req.end and req.end > today:
        raise HTTPException(status_code=400, detail="end 不能是未来日期")
    try:
        return etf_premium.sync_etf_premium(
            _data_dir(request), start=req.start, end=req.end,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — CLI/网络故障以明确 502 反馈
        raise HTTPException(status_code=502, detail=f"ETF 溢折率同步失败: {exc}") from exc
