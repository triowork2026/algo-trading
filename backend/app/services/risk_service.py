import re
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, RiskSettings, Strategy, SystemEvent, User
from app.risk.engine import RiskLimits

_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MONEY = ("max_capital", "max_order_value", "max_daily_loss", "max_exposure")
INTS = ("max_open_positions", "max_quantity", "stale_price_seconds")


class RiskError(Exception):
    pass


def get_settings(db: Session, user: User) -> RiskSettings:
    rs = db.scalar(select(RiskSettings).where(RiskSettings.user_id == user.id))
    if rs is None:
        rs = RiskSettings(user_id=user.id, compliance={})  # all zero => fail-closed
        db.add(rs)
        db.commit()
    return rs


def to_limits(rs: RiskSettings) -> RiskLimits:
    return RiskLimits(max_capital=rs.max_capital, max_order_value=rs.max_order_value, max_daily_loss=rs.max_daily_loss,
                      max_open_positions=rs.max_open_positions, max_quantity=rs.max_quantity,
                      max_exposure=rs.max_exposure, stale_price_seconds=rs.stale_price_seconds,
                      session_start=rs.session_start, session_end=rs.session_end,
                      allowed_instruments=tuple(rs.allowed_instruments) if rs.allowed_instruments is not None else None,
                      kill_switch=rs.kill_switch)


def serialize(rs: RiskSettings) -> dict:
    d = {k: str(getattr(rs, k)) for k in MONEY}
    d.update({k: getattr(rs, k) for k in INTS})
    d.update(session_start=rs.session_start, session_end=rs.session_end, allowed_instruments=rs.allowed_instruments,
             kill_switch=rs.kill_switch, unconfigured=to_limits(rs).unconfigured())
    return d


def update_settings(db: Session, user: User, data: dict) -> RiskSettings:
    rs = get_settings(db, user)
    changes = {}
    for k in MONEY:
        if k in data:
            x = Decimal(str(data[k]))
            if x < 0:
                raise RiskError(f"{k} must be >= 0")
            changes[k] = x
    for k in INTS:
        if k in data:
            if int(data[k]) < 0 or (k == "stale_price_seconds" and int(data[k]) < 1):
                raise RiskError(f"{k} is out of range")
            changes[k] = int(data[k])
    for k in ("session_start", "session_end"):
        if k in data:
            if not _HHMM.match(str(data[k])):
                raise RiskError(f"{k} must be HH:MM")
            changes[k] = data[k]
    if "allowed_instruments" in data:
        ai = data["allowed_instruments"]
        if ai is not None and not all(re.match(r"^(NSE|BSE):[A-Z0-9&\-]+$", str(x)) for x in ai):
            raise RiskError("allowed_instruments entries must look like NSE:SYMBOL")
        changes["allowed_instruments"] = ai
    s, e = changes.get("session_start", rs.session_start), changes.get("session_end", rs.session_end)
    if s >= e:
        raise RiskError("session_start must be before session_end")
    old = {k: str(getattr(rs, k)) for k in changes}
    for k, v in changes.items():
        setattr(rs, k, v)
    db.add(AuditLog(user_id=user.id, action="risk_settings_updated",
                    detail={"old": old, "new": {k: str(v) for k, v in changes.items()}}))
    db.commit()
    return rs


def set_kill_switch(db: Session, user: User, enabled: bool) -> dict:
    """ON: block new entries now, pause live-capable (manual/auto) strategies. Existing positions and
    protective exit orders are NOT touched; reconcile and manage them deliberately. OFF: nothing resumes automatically."""
    rs = get_settings(db, user)
    paused = 0
    rs.kill_switch = enabled
    if enabled:
        for s in db.scalars(select(Strategy).where(Strategy.is_active.is_(True), Strategy.paused.is_(False),
                                                    Strategy.execution_mode.in_(("manual", "auto")))):
            s.paused = True
            paused += 1
    db.add(AuditLog(user_id=user.id, action="kill_switch_on" if enabled else "kill_switch_off",
                    detail={"strategies_paused": paused}))
    db.add(SystemEvent(component="risk", level="WARN" if enabled else "INFO",
                       message=f"kill switch {'ENABLED' if enabled else 'disabled'}"))
    db.commit()
    return {"kill_switch": enabled, "strategies_paused": paused}
