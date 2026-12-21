"""Live (broker) trading API: compliance, instruments, orders, signals approval, positions, holdings, trades."""
import asyncio
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal as D
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.brokers.base import BrokerError
from app.brokers.registry import get_broker
from app.core.config import get_settings
from app.database.session import get_db
from app.execution import compliance
from app.execution.auto import protection_for, quantity_for, trail_jump_for
from app.execution.service import ExecutionBlocked, ExecutionService
from app.models import (AuditLog, Instrument, Order, OrderEvent, Position, Strategy, StrategyVersion, Trade,
                        TradeSignal, User)
from app.services import risk_service

compliance_r = APIRouter(prefix="/compliance", tags=["compliance"])
instruments_r = APIRouter(prefix="/instruments", tags=["instruments"])
orders_r = APIRouter(prefix="/orders", tags=["orders"])
signals_r = APIRouter(prefix="/signals", tags=["signals"])
positions_r = APIRouter(prefix="/positions", tags=["positions"])
holdings_r = APIRouter(prefix="/holdings", tags=["holdings"])
trades_r = APIRouter(prefix="/trades", tags=["trades"])
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


async def _with_service(db: Session, fn):
    """Fresh broker adapter per request (HTTP clients must not outlive their event loop)."""
    broker = get_broker(get_settings().broker)
    try:
        return await fn(ExecutionService(db, broker))
    finally:
        close = getattr(broker, "aclose", None)
        if close:
            await close()


def call(db: Session, fn):
    try:
        return asyncio.run(_with_service(db, fn))
    except ExecutionBlocked as e:
        raise HTTPException(409, {"stage": e.stage, "codes": e.codes, "message": str(e)}) from None
    except BrokerError as e:
        raise HTTPException(502, f"broker error: {str(e)[:200]}") from None


def _current_stop(o: Order) -> str | None:
    """The stop as the broker holds it now (it moves when trailing); falls back to the stop we placed."""
    trig = ((o.legs or {}).get("STOP_LOSS_LEG") or {}).get("trigger")
    return trig or (str(o.stop_price) if o.stop_price is not None else None)


def _order_dict(o: Order, ins: Instrument | None = None, events: list[OrderEvent] | None = None) -> dict:
    d = {"id": str(o.id), "symbol": f"{ins.exchange}:{ins.symbol}" if ins else None, "side": o.side, "type": o.order_type,
         "quantity": o.quantity, "filled_quantity": o.filled_quantity, "price": str(o.price) if o.price is not None else None,
         "avg_fill_price": str(o.avg_fill_price) if o.avg_fill_price is not None else None, "status": o.status,
         "broker_order_id": o.broker_order_id, "created_at": o.created_at.isoformat() if o.created_at else None,
         "needs_attention": o.status == "UNKNOWN" or o.protection == "unprotected",
         "stop_price": str(o.stop_price) if o.stop_price is not None else None,
         "target_price": str(o.target_price) if o.target_price is not None else None,
         "trail_jump": str(o.trail_jump) if o.trail_jump is not None else None,
         "current_stop": _current_stop(o),
         "protection": o.protection, "legs": o.legs or {}}
    if events is not None:
        d["events"] = [{"type": e.event_type, "payload": e.payload, "at": e.created_at.isoformat()} for e in events]
    return d


# ------------------------------------------------------------------ compliance
@compliance_r.get("")
def get_compliance(user: User = Depends(current_user), db: Session = Depends(get_db)):
    st = get_settings()
    rs = risk_service.get_settings(db, user)
    tgt = compliance.target_of_settings(st)
    return {"target": tgt, "live_trading_enabled": st.live_trading_enabled, "values": rs.compliance or {},
            "gate": {m: {"allowed": g.allowed, "missing": g.missing} for m in ("manual", "auto")
                     for g in [compliance.check(rs.compliance, st, tgt, m)]},
            "note": "Recording these items does not make trading permitted; confirm each with your broker. "
                    "Mock/sandbox targets move no real money and are not gated."}


@compliance_r.put("")
def put_compliance(body: dict[str, Any], user: User = Depends(current_user), db: Session = Depends(get_db)):
    rs = risk_service.get_settings(db, user)
    try:
        new = compliance.merge(rs.compliance, compliance.validate_update(body))
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    rs.compliance = new
    db.add(AuditLog(user_id=user.id, action="compliance_updated", detail={"fields": sorted(body)}))
    db.commit()
    return get_compliance(user, db)


# ------------------------------------------------------------------ instruments
@instruments_r.get("")
def search_instruments(q: str = Query("", max_length=40), limit: int = Query(20, ge=1, le=100),
                       user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Instrument).order_by(Instrument.symbol).limit(limit)
    if q:
        stmt = stmt.where(Instrument.symbol.ilike(f"{q.upper()}%"))
    return [{"exchange": i.exchange, "symbol": i.symbol, "name": i.name, "token": i.broker_token} for i in db.scalars(stmt)]


@instruments_r.post("/sync")
def sync_instruments(user: User = Depends(current_user), db: Session = Depends(get_db)):
    async def go(svc: ExecutionService):
        await svc.broker.authenticate()
        return await svc.broker.get_instruments()
    infos = call(db, go)
    have = {(i.exchange, i.symbol): i for i in db.scalars(select(Instrument))}
    added = 0
    for i in infos:
        cur = have.get((i.exchange, i.symbol))
        if cur is None:
            db.add(Instrument(exchange=i.exchange, symbol=i.symbol, broker_token=i.broker_token, name=i.name,
                              lot_size=i.lot_size, tick_size=i.tick_size))
            added += 1
        elif cur.broker_token != i.broker_token:
            cur.broker_token = i.broker_token
    db.add(AuditLog(user_id=user.id, action="instruments_synced", detail={"added": added, "total": len(infos)}))
    db.commit()
    return {"added": added, "total": len(infos)}


# ------------------------------------------------------------------ orders
class OrderIn(BaseModel):
    exchange: str = Field(pattern="^(NSE|BSE)$")
    symbol: str = Field(pattern=r"^[A-Z0-9&\-]{1,64}$")
    side: str = Field(pattern="^(BUY|SELL)$")
    quantity: int = Field(gt=0, le=1_000_000)
    order_type: str = Field(default="MARKET", pattern="^(MARKET|LIMIT)$")
    price: D | None = Field(default=None, gt=0)
    stop_price: D | None = Field(default=None, gt=0)      # protective stop-loss (BUY only; needs target_price too)
    target_price: D | None = Field(default=None, gt=0)    # protective target
    trail_jump: D | None = Field(default=None, gt=0)      # trailing-stop step in rupees (needs stop_price and target_price)
    client_key: str
    confirm: bool = False


def _instrument(db: Session, exchange: str, symbol: str) -> Instrument:
    ins = db.scalar(select(Instrument).where(Instrument.exchange == exchange, Instrument.symbol == symbol))
    if ins is None:
        raise HTTPException(404, f"{exchange}:{symbol} not found; sync instruments first")
    return ins


def _validate_order_in(b: OrderIn) -> None:
    if not KEY_RE.match(b.client_key):
        raise HTTPException(422, "client_key must be 8-64 chars of A-Z a-z 0-9 _ -")
    if b.order_type == "LIMIT" and b.price is None:
        raise HTTPException(422, "LIMIT orders need a price")
    if (b.stop_price is None) != (b.target_price is None):
        raise HTTPException(422, "stop_price and target_price must be given together")
    if b.stop_price is not None and b.side != "BUY":
        raise HTTPException(422, "protective orders apply to BUY entries only")
    if b.trail_jump is not None and b.stop_price is None:
        raise HTTPException(422, "a trailing stop needs a stop_price and a target_price")


@orders_r.post("/preview")
def preview_order(b: OrderIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _validate_order_in(b)
    ins = _instrument(db, b.exchange, b.symbol)

    async def go(svc: ExecutionService):
        acc = await svc.ensure_account(user)
        return svc.preview(user, acc, ins, b.side, b.quantity, b.price, b.client_key, "manual", b.stop_price, b.target_price, b.trail_jump)
    return call(db, go)


@orders_r.post("", status_code=201)
def place_order(b: OrderIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Manual order. The UI must show the preview and ask for confirmation; the backend requires confirm=true."""
    _validate_order_in(b)
    if not b.confirm:
        raise HTTPException(422, "confirm=true is required (explicit client approval)")
    ins = _instrument(db, b.exchange, b.symbol)
    db.add(AuditLog(user_id=user.id, action="manual_order_requested", detail={"symbol": b.symbol, "side": b.side, "qty": b.quantity}))
    db.commit()

    async def go(svc: ExecutionService):
        o = await svc.submit(user, ins, b.side, b.quantity, key=b.client_key, source="manual",
                             order_type=b.order_type, price=b.price, stop_price=b.stop_price, target_price=b.target_price,
                             trail_jump=b.trail_jump)
        return _order_dict(o, ins)
    return call(db, go)


@orders_r.get("")
def list_orders(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), status: str | None = None,
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(Order, Instrument).join(Instrument, Instrument.id == Order.instrument_id)
    if status:
        q = q.where(Order.status == status.upper())
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.execute(q.order_by(Order.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "items": [_order_dict(o, i) for o, i in rows], "target": compliance.target_of_settings(get_settings())}


def _get_order(db: Session, oid: str) -> Order:
    try:
        o = db.get(Order, uuid.UUID(oid))
    except ValueError:
        o = None
    if not o:
        raise HTTPException(404, "order not found")
    return o


@orders_r.post("/reconcile")
def reconcile(user: User = Depends(current_user), db: Session = Depends(get_db)):
    async def go(svc: ExecutionService):
        return {"orders": await svc.reconcile_orders(), "positions": await svc.reconcile_positions(user)}
    return call(db, go)


@orders_r.post("/postback/{secret}")
def postback(secret: str, payload: dict[str, Any], db: Session = Depends(get_db)):
    """Broker postback. The payload is NOT trusted: it only triggers a re-fetch of that order from the broker API.
    Disabled unless POSTBACK_SECRET is set; the secret is part of the URL."""
    import hmac
    want = get_settings().postback_secret
    if not want or not hmac.compare_digest(secret.encode(), want.encode()):
        raise HTTPException(404, "not found")
    oid, corr = str(payload.get("orderId", "")), str(payload.get("correlationId", ""))
    orders = list(db.scalars(select(Order).where(Order.status.in_(("PENDING", "SUBMITTED", "OPEN", "PARTIAL", "UNKNOWN")))))
    broker = get_broker(get_settings().broker)
    hit = next((o for o in orders if (oid and o.broker_order_id == oid)
                or (corr and broker.normalize_tag(o.idempotency_key) == corr)), None)
    if hit is None:
        return {"ok": True, "matched": False}

    async def go(svc: ExecutionService):
        if not hit.broker_order_id and oid and not db.scalar(select(Order).where(Order.broker_order_id == oid)):
            hit.broker_order_id = oid  # tag matched an UNKNOWN order; adopt, then verify with the broker
            db.commit()
        await svc.sync_order(hit)
    try:
        call(db, go)
    except HTTPException:
        pass  # polling reconciliation will catch up
    return {"ok": True, "matched": True}


@orders_r.get("/{oid}")
def get_order(oid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    o = _get_order(db, oid)
    ev = list(db.scalars(select(OrderEvent).where(OrderEvent.order_id == o.id).order_by(OrderEvent.created_at)))
    return _order_dict(o, db.get(Instrument, o.instrument_id), ev)


@orders_r.post("/{oid}/sync")
def sync_order(oid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    o = _get_order(db, oid)

    async def go(svc: ExecutionService):
        await svc.sync_order(o)
        return _order_dict(o, db.get(Instrument, o.instrument_id))
    return call(db, go)


@orders_r.post("/{oid}/cancel")
def cancel_order(oid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    o = _get_order(db, oid)
    db.add(AuditLog(user_id=user.id, action="order_cancel_requested", detail={"order": oid}))
    db.commit()

    async def go(svc: ExecutionService):
        await svc.cancel(o)
        return _order_dict(o, db.get(Instrument, o.instrument_id))
    return call(db, go)


class ResolveIn(BaseModel):
    outcome: str = Field(pattern="^(not_placed|placed)$")
    broker_order_id: str | None = Field(default=None, max_length=64)
    confirm: bool = False


@orders_r.post("/{oid}/resolve")
def resolve(oid: str, b: ResolveIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Operator decision for an UNKNOWN order after checking the broker's own console/app."""
    if not b.confirm:
        raise HTTPException(422, "confirm=true is required")
    o = _get_order(db, oid)
    broker = get_broker(get_settings().broker)
    try:
        ExecutionService(db, broker).resolve_unknown(user, o, b.outcome, b.broker_order_id)
    except ExecutionBlocked as e:
        raise HTTPException(409, {"stage": e.stage, "codes": e.codes, "message": str(e)}) from None
    return _order_dict(o, db.get(Instrument, o.instrument_id))


# ------------------------------------------------------------------ signals (manual approval)
def _signal_dict(db: Session, s: TradeSignal) -> dict:
    v = db.get(StrategyVersion, s.strategy_version_id)
    st = db.get(Strategy, v.strategy_id)
    ins = db.get(Instrument, s.instrument_id)
    age = (datetime.now(timezone.utc) - s.created_at).total_seconds() if s.created_at else None
    return {"id": str(s.id), "strategy": st.name, "strategy_mode": st.execution_mode, "version": v.version,
            "symbol": f"{ins.exchange}:{ins.symbol}", "side": s.side, "status": s.status,
            "reasons": s.reason.get("conditions", s.reason), "blocked": s.reason.get("blocked"),
            "candle_refs": s.candle_refs, "created_at": s.created_at.isoformat() if s.created_at else None,
            "age_s": age, "expired": age is not None and age > get_settings().signal_max_age_s}


@signals_r.get("")
def list_signals(status: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                 user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(TradeSignal)
    if status:
        q = q.where(TradeSignal.status == status)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(TradeSignal.created_at.desc()).offset((page - 1) * page_size).limit(page_size))
    return {"total": total, "items": [_signal_dict(db, s) for s in rows]}


def _signal(db: Session, sid: str) -> TradeSignal:
    try:
        s = db.get(TradeSignal, uuid.UUID(sid))
    except ValueError:
        s = None
    if not s:
        raise HTTPException(404, "signal not found")
    return s


@signals_r.post("/{sid}/preview")
def preview_signal(sid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    sig = _signal(db, sid)
    ins = db.get(Instrument, sig.instrument_id)

    async def go(svc: ExecutionService):
        acc = await svc.ensure_account(user)
        qty = quantity_for(db, user, svc, ins, sig, svc.held_qty(acc, ins.id))
        try:
            stop, target = protection_for(db, svc, ins, sig)
            jump = trail_jump_for(db, svc, ins, sig) if stop is not None else None
        except ExecutionBlocked as e:
            stop = target = jump = None
            out_problem = str(e)
        else:
            out_problem = None
        out = svc.preview(user, acc, ins, sig.side, max(qty, 1), None, sig.dedupe_key, "manual", stop, target, jump)
        if out_problem:
            out["protection_problems"].append(out_problem)
            out["can_submit"] = False
        out.update(quantity=qty, signal=_signal_dict(db, sig), stop_price=str(stop) if stop else None, target_price=str(target) if target else None,
                   trail_jump=str(jump) if jump else None)
        if sig.status != "new":
            out["can_submit"] = False
        if _signal_dict(db, sig)["expired"]:
            out["can_submit"] = False
            out["expired"] = True
        return out
    return call(db, go)


class ConfirmIn(BaseModel):
    confirm: bool = False


@signals_r.post("/{sid}/approve")
def approve_signal(sid: str, b: ConfirmIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not b.confirm:
        raise HTTPException(422, "confirm=true is required (explicit client approval)")
    sig = _signal(db, sid)
    if sig.status != "new":
        raise HTTPException(409, f"signal is already {sig.status}")
    if _signal_dict(db, sig)["expired"]:
        raise HTTPException(409, "signal has expired; wait for a fresh signal")
    ins = db.get(Instrument, sig.instrument_id)
    db.add(AuditLog(user_id=user.id, action="signal_approved", detail={"signal": sid}))
    db.commit()

    async def go(svc: ExecutionService):
        acc = await svc.ensure_account(user)
        qty = quantity_for(db, user, svc, ins, sig, svc.held_qty(acc, ins.id))
        if qty <= 0:
            raise ExecutionBlocked("sizing", ["NO_QUANTITY"], "quantity resolves to zero (no price or nothing held)")
        stop, target = protection_for(db, svc, ins, sig)
        jump = trail_jump_for(db, svc, ins, sig) if stop is not None else None
        o = await svc.submit(user, ins, sig.side, qty, key=sig.dedupe_key, source="manual", signal=sig,
                             stop_price=stop, target_price=target, trail_jump=jump)
        sig.status = "submitted"
        db.commit()
        return _order_dict(o, ins)
    return call(db, go)


@signals_r.post("/{sid}/reject")
def reject_signal(sid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    sig = _signal(db, sid)
    if sig.status != "new":
        raise HTTPException(409, f"signal is already {sig.status}")
    sig.status = "rejected"
    db.add(AuditLog(user_id=user.id, action="signal_rejected", detail={"signal": sid}))
    db.commit()
    return _signal_dict(db, sig)


# ------------------------------------------------------------------ positions / holdings / trades
@positions_r.get("")
def list_positions(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(Position, Instrument).join(Instrument, Instrument.id == Position.instrument_id)
                      .where(Position.quantity != 0).order_by(Instrument.symbol)).all()
    from app.execution.prices import price_source
    prices = price_source(db)
    out = []
    for p, i in rows:
        px = prices.get(i.broker_token)
        bo = db.scalar(select(Order).where(Order.broker_account_id == p.broker_account_id, Order.instrument_id == i.id, Order.protection != "none")
                       .order_by(Order.created_at.desc()).limit(1))
        out.append({"protection": bo.protection if bo else "none", "stop_price": str(bo.stop_price) if bo and bo.stop_price else None,
                    "target_price": str(bo.target_price) if bo and bo.target_price else None,
                    "trail_jump": str(bo.trail_jump) if bo and bo.trail_jump else None, "current_stop": _current_stop(bo) if bo else None, "id": str(p.id), "symbol": f"{i.exchange}:{i.symbol}", "quantity": p.quantity, "avg_price": str(p.avg_price),
                    "last_price": str(px[0]) if px else None,
                    "unrealized_pnl": str((px[0] - p.avg_price) * p.quantity) if px else None,
                    "realized_pnl": str(p.realized_pnl), "reconciled_at": p.reconciled_at.isoformat() if p.reconciled_at else None})
    return {"items": out}


@positions_r.post("/{pid}/exit")
def exit_position(pid: str, b: ConfirmIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Controlled way to manage an existing position (also when the kill switch is on): a normal SELL through gate + risk."""
    if not b.confirm:
        raise HTTPException(422, "confirm=true is required")
    try:
        p = db.get(Position, uuid.UUID(pid))
    except ValueError:
        p = None
    if not p or p.quantity <= 0:
        raise HTTPException(404, "no open position")
    ins = db.get(Instrument, p.instrument_id)
    db.add(AuditLog(user_id=user.id, action="position_exit_requested", detail={"position": pid, "qty": p.quantity}))
    db.commit()

    async def go(svc: ExecutionService):
        o = await svc.submit(user, ins, "SELL", p.quantity, key=f"exit-{uuid.uuid4().hex[:20]}", source="manual")
        return _order_dict(o, ins)
    return call(db, go)


@holdings_r.get("")
def holdings(user: User = Depends(current_user), db: Session = Depends(get_db)):
    async def go(svc: ExecutionService):
        await svc.broker.authenticate()
        hs = await svc.broker.get_holdings()
        toks = {i.broker_token: i for i in db.scalars(select(Instrument))}
        return {"source": "broker", "items": [{"token": h.broker_token, "symbol": (f"{toks[h.broker_token].exchange}:{toks[h.broker_token].symbol}"
                                                                                    if h.broker_token in toks else h.broker_token),
                                               "quantity": h.quantity, "avg_price": str(h.avg_price)} for h in hs]}
    return call(db, go)


@trades_r.get("")
def list_trades(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    total = db.scalar(select(func.count()).select_from(Trade))
    rows = db.execute(select(Trade, Order, Instrument).join(Order, Order.id == Trade.order_id)
                      .join(Instrument, Instrument.id == Order.instrument_id)
                      .order_by(Trade.executed_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "items": [{"id": str(t.id), "symbol": f"{i.exchange}:{i.symbol}", "side": t.side, "quantity": t.quantity,
                                       "price": str(t.price), "realized_pnl": str(t.realized_pnl), "order_id": str(o.id),
                                       "executed_at": t.executed_at.isoformat()} for t, o, i in rows]}
