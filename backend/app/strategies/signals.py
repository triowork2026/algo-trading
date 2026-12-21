import hashlib
import uuid

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import TradeSignal
from app.strategies.evaluator import SignalResult


def dedupe_key(version_id: uuid.UUID, instrument_id: uuid.UUID, action: str, refs: dict[str, str]) -> str:
    """Same strategy version + instrument + action + trigger candle => same key => one signal."""
    trigger = max(refs.values()) if refs else ""
    return hashlib.sha256(f"{version_id}|{instrument_id}|{action}|{trigger}".encode()).hexdigest()


def record_signal(db: Session, version_id: uuid.UUID, instrument_id: uuid.UUID, res: SignalResult) -> uuid.UUID | None:
    """Persist a signal with its reasons and exact candle refs. Returns id, or None if duplicate/no action."""
    if res.action is None:
        return None
    stmt = insert(TradeSignal).values(
        id=uuid.uuid4(), strategy_version_id=version_id, instrument_id=instrument_id, side=res.action,
        reason={"conditions": res.reasons}, candle_refs=res.candle_refs,
        dedupe_key=dedupe_key(version_id, instrument_id, res.action, res.candle_refs)
    ).on_conflict_do_nothing(index_elements=["dedupe_key"]).returning(TradeSignal.id)
    row = db.execute(stmt).first()
    db.commit()
    return row[0] if row else None
