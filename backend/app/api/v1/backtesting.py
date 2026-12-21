import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.database.session import get_db
from app.models import BacktestRun, User
from app.services import backtest_service as svc

router = APIRouter(prefix="/backtesting", tags=["backtesting"])


class RunIn(BaseModel):
    strategy_id: str
    start: date
    end: date
    initial_capital: Decimal = Field(gt=0, le=Decimal("1000000000"))
    brokerage_pct: float | None = None
    brokerage_flat: float | None = None
    brokerage_cap: float | None = None
    stt_pct_sell: float | None = None
    exchange_pct: float | None = None
    sebi_pct: float | None = None
    stamp_pct_buy: float | None = None
    gst_pct: float | None = None
    slippage_bps: float | None = None


@router.post("/run", status_code=201)
def run(body: RunIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    costs = body.model_dump(exclude={"strategy_id", "start", "end", "initial_capital"})
    try:
        r = svc.run(db, user, body.strategy_id, body.start, body.end, body.initial_capital, costs)
    except svc.BacktestError as e:
        raise HTTPException(e.status, str(e)) from None
    return svc.serialize(r)


@router.get("/runs")
def runs(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
         user: User = Depends(current_user), db: Session = Depends(get_db)):
    total = db.scalar(select(func.count()).select_from(BacktestRun))
    rows = db.scalars(select(BacktestRun).order_by(BacktestRun.created_at.desc()).offset((page - 1) * page_size).limit(page_size))
    return {"total": total, "items": [svc.serialize(r, full=False) for r in rows]}


@router.get("/runs/{rid}")
def get_run(rid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        r = db.get(BacktestRun, uuid.UUID(rid))
    except ValueError:
        r = None
    if not r:
        raise HTTPException(404, "run not found")
    return svc.serialize(r)
