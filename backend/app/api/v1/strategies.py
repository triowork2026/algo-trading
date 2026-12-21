import threading
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.database.session import get_db
from app.models import Strategy, User
from app.services import strategy_service as svc
from app.strategies import predefined
from app.strategies.schema import StrategyConfig, validation_errors

builder = APIRouter(prefix="/strategy-builder", tags=["strategy-builder"])
strategies = APIRouter(prefix="/strategies", tags=["strategies"])


def _python_enabled() -> None:
    from app.core.config import get_settings
    if not get_settings().python_ui_enabled:
        raise HTTPException(404, "Python strategy editor is disabled")


python = APIRouter(prefix="/python-strategies", tags=["python-strategies"], dependencies=[Depends(_python_enabled)])


def _cfg(raw: dict) -> StrategyConfig:
    try:
        return StrategyConfig.model_validate(raw)
    except ValidationError as e:
        raise HTTPException(422, [{"loc": ".".join(map(str, x["loc"])), "msg": x["msg"]} for x in e.errors()]) from None


def _wrap(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except svc.StrategyError as e:
        raise HTTPException(e.status, str(e)) from None


class ConfigIn(BaseModel):
    config: dict[str, Any]
    source: str | None = None


class PredefinedIn(BaseModel):
    key: str
    exchange: str
    symbol: str
    position_sizing: dict[str, Any]
    params: dict[str, Any] | None = None
    stop_loss_pct: float | None = None
    target_pct: float | None = None
    trailing_stop_pct: float | None = None


# ---- builder
@builder.post("/validate")
def validate(body: ConfigIn, user: User = Depends(current_user)):
    errs = validation_errors(body.config)
    return {"valid": not errs, "errors": errs,
            "timeframes": StrategyConfig.model_validate(body.config).timeframes if not errs else []}


@builder.get("/predefined")
def list_predefined(user: User = Depends(current_user)):
    return [{"key": k, **v} for k, v in predefined.PREDEFINED.items()]


@builder.post("/predefined")
def build_predefined(body: PredefinedIn, user: User = Depends(current_user)):
    try:
        cfg = predefined.build(body.key, body.exchange, body.symbol, body.position_sizing, body.params,
                               body.stop_loss_pct, body.target_pct, trailing_stop_pct=body.trailing_stop_pct)
    except (ValueError, ValidationError) as e:
        raise HTTPException(422, str(e)) from None
    return cfg.model_dump(mode="json")


# ---- strategies
@strategies.get("")
def list_strategies(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    total = db.scalar(select(func.count()).select_from(Strategy))
    rows = db.scalars(select(Strategy).order_by(Strategy.created_at.desc()).offset((page - 1) * page_size).limit(page_size))
    return {"total": total, "page": page, "page_size": page_size, "items": [svc.serialize(db, s) for s in rows]}


@strategies.post("", status_code=201)
def create(body: ConfigIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return svc.serialize(db, _wrap(svc.create_strategy, db, user, _cfg(body.config), body.source), True)


@strategies.get("/{sid}")
def get(sid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return svc.serialize(db, _wrap(svc.get_or_404, db, sid), True)


@strategies.post("/{sid}/versions", status_code=201)
def add_version(sid: str, body: ConfigIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = _wrap(svc.get_or_404, db, sid)
    _wrap(svc.new_version, db, user, s, _cfg(body.config), body.source)
    return svc.serialize(db, s, True)


def _action(sid, user, db, fn):
    s = _wrap(svc.get_or_404, db, sid)
    _wrap(fn, db, user, s)
    return svc.serialize(db, s)


@strategies.post("/{sid}/activate")
def activate(sid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _action(sid, user, db, svc.activate)


@strategies.post("/{sid}/deactivate")
def deactivate(sid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _action(sid, user, db, lambda d, u, s: svc.set_state(d, u, s, active=False, paused=False))


@strategies.post("/{sid}/pause")
def pause(sid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _action(sid, user, db, lambda d, u, s: svc.set_state(d, u, s, paused=True))


@strategies.post("/{sid}/resume")
def resume(sid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _action(sid, user, db, lambda d, u, s: svc.set_state(d, u, s, paused=False))


# ---- python
_sem = threading.BoundedSemaphore(2)


class SourceIn(BaseModel):
    source: str
    timeframes: list[str] = ["5m"]


@python.post("/validate")
def validate_py(body: SourceIn, user: User = Depends(current_user)):
    from app.strategies.pysandbox.validator import validate_source
    issues = validate_source(body.source)
    return {"valid": not issues, "issues": [{"line": i.line, "msg": i.msg} for i in issues]}


@python.post("/test-run")
def test_run(body: SourceIn, user: User = Depends(current_user)):
    """Runs the strategy in the sandbox against SYNTHETIC DEMO candles. Not market data; never places orders."""
    import asyncio

    from app.brokers.mock.adapter import MockBroker
    from app.market_data.sessions import IST, MarketCalendar
    from app.strategies.evaluator import build_market_data
    from app.strategies.pysandbox.runner import SandboxError, run_python_strategy
    bad = [t for t in body.timeframes if t not in ("1m", "3m", "5m", "15m", "30m", "1h", "1d")]
    if bad or not body.timeframes:
        raise HTTPException(422, "invalid timeframes")
    if not _sem.acquire(blocking=False):
        raise HTTPException(429, "sandbox busy; try again shortly")
    try:
        async def demo():
            b = MockBroker()
            await b.authenticate()
            s = datetime(2026, 1, 5, 9, 15, tzinfo=IST)
            return await b.get_historical_data("1001", "1m", s, s + timedelta(minutes=375))
        raw = asyncio.run(demo())
        md = build_market_data(raw, body.timeframes, raw[-1].ts + timedelta(minutes=1), MarketCalendar())
        try:
            r = run_python_strategy(body.source, md, body.timeframes)
        except SandboxError as e:
            return {"ok": False, "error": str(e), "demo_data": True}
        return {"ok": True, "action": r.action, "network_isolated": r.network_isolated, "demo_data": True}
    finally:
        _sem.release()
