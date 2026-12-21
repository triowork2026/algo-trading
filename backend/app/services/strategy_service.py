import hashlib
import json
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Strategy, StrategyPython, StrategyRule, StrategyVersion, User
from app.core.config import get_settings
from app.execution import compliance, protection
from app.services import risk_service
from app.strategies.pysandbox.validator import validate_source
from app.strategies.schema import StrategyConfig


class StrategyError(Exception):
    def __init__(self, msg: str, status: int = 422):
        super().__init__(msg)
        self.status = status


def _canonical(cfg: StrategyConfig, source: str | None) -> tuple[dict, str]:
    d = cfg.model_dump(mode="json")
    blob = json.dumps({"config": d, "source": source}, sort_keys=True)
    return d, hashlib.sha256(blob.encode()).hexdigest()


def _audit(db: Session, user: User, action: str, detail: dict) -> None:
    db.add(AuditLog(user_id=user.id, action=action, detail=detail))


def _check(cfg: StrategyConfig, source: str | None) -> None:
    if cfg.kind == "python":
        if not source:
            raise StrategyError("python strategies require source")
        issues = validate_source(source)
        if issues:
            raise StrategyError("; ".join(f"line {i.line}: {i.msg}" for i in issues))
    elif source:
        raise StrategyError("source is only valid for python strategies")


def _add_version(db: Session, s: Strategy, cfg: StrategyConfig, source: str | None) -> StrategyVersion:
    d, h = _canonical(cfg, source)
    n = (db.scalar(select(func.max(StrategyVersion.version)).where(StrategyVersion.strategy_id == s.id)) or 0) + 1
    v = StrategyVersion(strategy_id=s.id, version=n, config=d, config_hash=h)
    db.add(v)
    db.flush()
    for section in ("entry", "exit"):
        g = d.get(section)
        for pos, c in enumerate(g["conditions"] if g else []):
            db.add(StrategyRule(version_id=v.id, section=section, position=pos, rule={"op": g["op"], **c}))
    if source is not None:
        db.add(StrategyPython(version_id=v.id, source=source, source_sha256=hashlib.sha256(source.encode()).hexdigest(),
                              validated=True))
    s.current_version_id = v.id
    return v


def _python_allowed(cfg: StrategyConfig) -> None:
    from app.core.config import get_settings
    if cfg.kind == "python" and not get_settings().python_ui_enabled:
        raise StrategyError("Python strategies are disabled (PYTHON_UI_ENABLED=false)", 403)


def create_strategy(db: Session, user: User, cfg: StrategyConfig, source: str | None = None) -> Strategy:
    _python_allowed(cfg)
    _check(cfg, source)
    if db.scalar(select(Strategy).where(Strategy.name == cfg.name)):
        raise StrategyError("a strategy with this name already exists", 409)
    s = Strategy(name=cfg.name, description=cfg.description, kind=cfg.kind, execution_mode=cfg.execution_mode)
    db.add(s)
    db.flush()
    v = _add_version(db, s, cfg, source)
    _audit(db, user, "strategy_created", {"strategy_id": str(s.id), "version": v.version})
    db.commit()
    return s


def new_version(db: Session, user: User, s: Strategy, cfg: StrategyConfig, source: str | None = None) -> StrategyVersion:
    _python_allowed(cfg)
    _check(cfg, source)
    if cfg.kind != s.kind:
        raise StrategyError("strategy kind cannot change")
    if cfg.name != s.name:
        raise StrategyError("rename is not supported; create a new strategy")
    cur = db.get(StrategyVersion, s.current_version_id)
    _, h = _canonical(cfg, source)
    if cur and cur.config_hash == h:
        raise StrategyError("no changes from the current version", 409)
    v = _add_version(db, s, cfg, source)
    s.execution_mode = cfg.execution_mode
    # A changed strategy must be re-activated deliberately.
    s.is_active = False
    _audit(db, user, "strategy_version_created", {"strategy_id": str(s.id), "version": v.version})
    db.commit()
    return v


def activate(db: Session, user: User, s: Strategy) -> None:
    v = db.get(StrategyVersion, s.current_version_id)
    cfg = StrategyConfig.model_validate(v.config)  # never activate an invalid strategy
    src = db.scalar(select(StrategyPython.source).where(StrategyPython.version_id == v.id))
    _check(cfg, src)
    if s.execution_mode in ("manual", "auto"):
        st = get_settings()
        if cfg.stop_loss_pct or cfg.target_pct:
            if not (cfg.stop_loss_pct and cfg.target_pct):
                raise StrategyError("live protective orders need BOTH stop_loss_pct and target_pct (the broker's bracket order "
                                    "takes both); set both or remove them", 409)
            if not protection.brackets_supported(st):
                raise StrategyError("this broker environment cannot hold protective orders (Dhan sandbox has no Super Orders), "
                                    "so a live strategy with stop-loss/target would run unprotected; remove them or use paper mode", 409)
        user_rs = risk_service.get_settings(db, user)
        gate = compliance.check(user_rs.compliance, st, compliance.target_of_settings(st), s.execution_mode)
        if not gate.allowed:
            raise StrategyError("compliance gate not satisfied: " + "; ".join(gate.missing), 409)
    s.is_active, s.paused = True, False
    _audit(db, user, "strategy_activated", {"strategy_id": str(s.id), "version": v.version, "mode": s.execution_mode})
    db.commit()


def set_state(db: Session, user: User, s: Strategy, *, active: bool | None = None, paused: bool | None = None) -> None:
    if active is not None:
        s.is_active = active
    if paused is not None:
        if paused and not s.is_active:
            raise StrategyError("only active strategies can be paused", 409)
        s.paused = paused
    _audit(db, user, "strategy_state_changed", {"strategy_id": str(s.id), "active": s.is_active, "paused": s.paused})
    db.commit()


def serialize(db: Session, s: Strategy, with_config: bool = False) -> dict:
    v = db.get(StrategyVersion, s.current_version_id) if s.current_version_id else None
    out = {"id": str(s.id), "name": s.name, "description": s.description, "kind": s.kind,
           "execution_mode": s.execution_mode, "is_active": s.is_active, "paused": s.paused,
           "status": "paused" if s.paused else "running" if s.is_active else "inactive",
           "version": v.version if v else None, "version_id": str(v.id) if v else None,
           "created_at": s.created_at.isoformat() if s.created_at else None}
    if v and with_config:
        out["config"] = v.config
        out["source"] = db.scalar(select(StrategyPython.source).where(StrategyPython.version_id == v.id))
    return out


def get_or_404(db: Session, sid: str) -> Strategy:
    try:
        s = db.get(Strategy, uuid.UUID(sid))
    except ValueError:
        s = None
    if not s:
        raise StrategyError("strategy not found", 404)
    return s
