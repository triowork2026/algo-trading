"""Phase 6: reports (read-only, exportable), system monitoring, audit log, effective settings."""
import csv
import io
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal as D

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.config import get_settings
from app.database.session import get_db
from app.execution import compliance
from app.execution.prices import price_source
from app.models import AuditLog, Instrument, Order, Strategy, SystemEvent, Trade, User
from app.brokers.dhan import tokens
from app.services import heartbeat, risk_service

reports_r = APIRouter(prefix="/reports", tags=["reports"])
system_ops_r = APIRouter(prefix="/system", tags=["system"])
audit_r = APIRouter(prefix="/audit-logs", tags=["audit"])
settings_r = APIRouter(prefix="/settings", tags=["settings"])

GROSS_NOTE = ("Realized P&L is gross: before brokerage, statutory charges and taxes. "
              "Figures come from this app's own records of broker-reported fills; they are not a contract note or tax statement.")
HEARTBEAT_STALE_S = 120


def _range(frm: date | None, to: date | None) -> tuple[datetime, datetime]:
    to = to or datetime.now(timezone.utc).date()
    frm = frm or to - timedelta(days=29)
    if frm > to:
        raise HTTPException(422, "from must not be after to")
    if (to - frm).days > 366:
        raise HTTPException(422, "range limited to 366 days")
    return (datetime.combine(frm, time.min, tzinfo=timezone.utc), datetime.combine(to + timedelta(days=1), time.min, tzinfo=timezone.utc))


def _safe(v) -> str:
    """CSV formula-injection guard for spreadsheet apps."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def _csv(name: str, header: list[str], rows: list[list]) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    for r in rows:
        w.writerow([_safe(c) for c in r])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@reports_r.get("/summary")
def summary(frm: date | None = Query(None, alias="from"), to: date | None = None,
            user: User = Depends(current_user), db: Session = Depends(get_db)):
    a, b = _range(frm, to)
    trades = db.execute(select(Trade, Instrument).join(Order, Order.id == Trade.order_id)
                        .join(Instrument, Instrument.id == Order.instrument_id)
                        .where(Trade.executed_at >= a, Trade.executed_at < b).order_by(Trade.executed_at)).all()
    daily: dict[str, D] = defaultdict(lambda: D(0))
    per_sym: dict[str, dict] = {}
    wins = losses = 0
    total = turnover = D(0)
    for t, i in trades:
        d = t.executed_at.astimezone(timezone.utc).date().isoformat()
        daily[d] += t.realized_pnl
        total += t.realized_pnl
        turnover += t.price * t.quantity
        s = per_sym.setdefault(f"{i.exchange}:{i.symbol}", {"symbol": f"{i.exchange}:{i.symbol}", "trades": 0, "quantity": 0, "realized_pnl": D(0)})
        s["trades"] += 1; s["quantity"] += t.quantity; s["realized_pnl"] += t.realized_pnl
        if t.realized_pnl > 0: wins += 1
        elif t.realized_pnl < 0: losses += 1
    cum, curve = D(0), []
    for d in sorted(daily):
        cum += daily[d]
        curve.append({"date": d, "pnl": str(daily[d]), "cumulative": str(cum)})
    ords = dict(db.execute(select(Order.status, func.count()).where(Order.created_at >= a, Order.created_at < b).group_by(Order.status)).all())
    closed = wins + losses
    return {"from": a.date().isoformat(), "to": (b - timedelta(days=1)).date().isoformat(), "note": GROSS_NOTE,
            "is_demo_data": get_settings().is_simulated,
            "trades": len(trades), "turnover": str(turnover), "realized_pnl": str(total), "wins": wins, "losses": losses,
            "win_rate_pct": round(100 * wins / closed, 1) if closed else None,
            "orders_by_status": ords, "daily": curve,
            "by_symbol": [{**v, "realized_pnl": str(v["realized_pnl"])} for v in sorted(per_sym.values(), key=lambda x: x["symbol"])]}


@reports_r.get("/trades.csv")
def trades_csv(frm: date | None = Query(None, alias="from"), to: date | None = None,
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    a, b = _range(frm, to)
    rows = db.execute(select(Trade, Order, Instrument).join(Order, Order.id == Trade.order_id).join(Instrument, Instrument.id == Order.instrument_id)
                      .where(Trade.executed_at >= a, Trade.executed_at < b).order_by(Trade.executed_at)).all()
    return _csv("trades.csv", ["executed_at_utc", "exchange", "symbol", "side", "quantity", "price", "fees", "realized_pnl_gross", "order_id"],
                [[t.executed_at.isoformat(), i.exchange, i.symbol, t.side, t.quantity, t.price, t.fees, t.realized_pnl, o.id] for t, o, i in rows])


@reports_r.get("/orders.csv")
def orders_csv(frm: date | None = Query(None, alias="from"), to: date | None = None,
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    a, b = _range(frm, to)
    rows = db.execute(select(Order, Instrument).join(Instrument, Instrument.id == Order.instrument_id)
                      .where(Order.created_at >= a, Order.created_at < b).order_by(Order.created_at)).all()
    return _csv("orders.csv", ["created_at_utc", "exchange", "symbol", "side", "type", "quantity", "filled", "price", "avg_fill_price", "status", "broker_order_id"],
                [[o.created_at.isoformat(), i.exchange, i.symbol, o.side, o.order_type, o.quantity, o.filled_quantity, o.price, o.avg_fill_price, o.status, o.broker_order_id] for o, i in rows])


# ------------------------------------------------------------------ monitoring
@system_ops_r.get("/status")
def status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    st = get_settings()
    try:
        db.execute(text("select 1")); db_ok = True
    except Exception:  # noqa: BLE001
        db_ok = False
    now = datetime.now(timezone.utc)
    beats = heartbeat.last_beats(db)
    workers = {}
    for name, b in beats.items():
        age = (now - datetime.fromisoformat(b["at"])).total_seconds()
        workers[name] = {**b, "age_s": round(age), "healthy": age <= HEARTBEAT_STALE_S}
    rs = risk_service.get_settings(db, user)
    unknown = db.scalar(select(func.count()).select_from(Order).where(Order.status == "UNKNOWN"))
    active = db.scalar(select(func.count()).select_from(Order).where(Order.status.in_(("PENDING", "SUBMITTED", "OPEN", "PARTIAL"))))
    src = price_source(db)
    ages = [a for _, a in (src.get(t) or (None, None) for t in {i.broker_token for i in db.scalars(select(Instrument))}) if a is not None]
    errs = db.scalar(select(func.count()).select_from(SystemEvent).where(
        SystemEvent.level.in_(("ERROR", "WARN")), SystemEvent.created_at >= now - timedelta(hours=24), ~SystemEvent.component.like("heartbeat:%")))
    alerts = []
    if not db_ok: alerts.append("Database unreachable")
    if unknown: alerts.append(f"{unknown} order(s) with UNKNOWN outcome need operator review")
    unprot = db.scalar(select(func.count()).select_from(Order).where(Order.protection == "unprotected"))
    if unprot: alerts.insert(0, f"{unprot} position(s) lost their protective stop-loss/target orders: act now (Positions page / broker app)")
    if rs.kill_switch: alerts.append("Kill switch is ACTIVE")
    if "execution_loop" not in workers: alerts.append("Execution worker has never reported; reconciliation may not be running")
    elif not workers["execution_loop"]["healthy"]: alerts.append("Execution worker heartbeat is stale")
    n_active = db.scalar(select(func.count()).select_from(Strategy).where(Strategy.is_active.is_(True), Strategy.paused.is_(False)))
    sw = workers.get("strategy_loop")
    if n_active and sw is None: alerts.append(f"{n_active} strategy(ies) are active but the strategy worker has never reported: nothing is evaluating them")
    elif n_active and sw and not sw["healthy"]: alerts.append("Strategy worker heartbeat is stale: active strategies are not being evaluated")
    if not st.is_simulated:
        mw = workers.get("market_loop")
        if mw is None: alerts.append("Market worker has never reported: no live prices, orders will be blocked as STALE_PRICE")
        elif not mw["healthy"]: alerts.append("Market worker heartbeat is stale")
        elif mw["message"].startswith("idle"): alerts.append("Market worker is idle: no DHAN_FEED_* credentials configured, so there are no live prices")
    if not st.python_ui_enabled:
        hidden = db.scalar(select(func.count()).select_from(Strategy).where(Strategy.kind == "python", Strategy.is_active.is_(True)))
        if hidden: alerts.append(f"{hidden} active Python strategy(ies) are hidden because PYTHON_UI_ENABLED=false; they keep running until deactivated")
    if st.broker == "dhan":
        for role in (("order",) if st.dhan_env == "production" else ()) + (("feed",) if st.dhan_feed_access_token else ()):
            ts = tokens.status(role, st)
            if ts["state"] == "expired":
                alerts.insert(0, f"Dhan {role} token has EXPIRED: generate a new one at web.dhan.co and run set_token (RUNBOOK)")
            elif ts["state"] == "expiring":
                alerts.append(f"Dhan {role} token expires in {ts['remaining_s'] // 3600} h and was not renewed yet (see token_renewal heartbeat)")
    if st.broker == "dhan" and st.dhan_env == "production" and st.live_trading_enabled:
        os_ = workers.get("order_stream")
        if os_ is None: alerts.append("Order update stream has never reported (30 s polling continues)")
        elif not os_["healthy"] or not os_["message"].startswith("connected"):
            alerts.append("Order update stream disconnected (30 s polling continues)")
    return {"database": db_ok, "broker": st.broker, "target": compliance.target_of_settings(st), "demo_mode": st.demo_mode,
            "live_trading_enabled": st.live_trading_enabled, "kill_switch": rs.kill_switch, "workers": workers,
            "orders": {"active": active, "unknown": unknown, "unprotected": unprot},
            "price_feed": {"instruments_with_price": len(ages), "freshest_age_s": round(min(ages), 1) if ages else None},
            "warnings_24h": errs, "active_strategies": db.scalar(select(func.count()).select_from(Strategy).where(Strategy.is_active.is_(True))),
            "alerts": alerts}


@system_ops_r.get("/events")
def events(level: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
           user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(SystemEvent).where(~SystemEvent.component.like("heartbeat:%"))
    if level:
        q = q.where(SystemEvent.level == level.upper())
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(SystemEvent.created_at.desc()).offset((page - 1) * page_size).limit(page_size))
    return {"total": total, "items": [{"id": str(e.id), "component": e.component, "level": e.level, "message": e.message, "at": e.created_at.isoformat()} for e in rows]}


@audit_r.get("")
def audit(action: str | None = Query(None, max_length=64), page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
          user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(AuditLog)
    if action:
        q = q.where(AuditLog.action == action)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size))
    return {"total": total, "items": [{"id": str(a.id), "action": a.action, "detail": a.detail, "at": a.created_at.isoformat()} for a in rows]}


# ------------------------------------------------------------------ settings (read-only, no secrets)
@settings_r.get("")
def effective_settings(user: User = Depends(current_user)):
    s = get_settings()
    return {"broker": s.broker, "dhan_env": s.dhan_env,
            "target": compliance.target_of_settings(s), "live_trading_enabled": s.live_trading_enabled, "demo_mode": s.demo_mode,
            "credentials": {"dhan_client_id": bool(s.dhan_client_id), "dhan_access_token": bool(s.dhan_access_token), "dhan_feed_access_token": bool(s.dhan_feed_access_token), "postback_secret": bool(s.postback_secret)},
            "signal_max_age_s": s.signal_max_age_s,
            "note": "Read-only. Change these in the server's .env and restart; secrets are never shown or editable here."}
