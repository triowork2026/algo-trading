"""Worker heartbeats: one row per component, updated in place (no log flooding)."""
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import SystemEvent

PREFIX = "heartbeat:"


def beat(db: Session, name: str, message: str = "ok", now: datetime | None = None) -> None:
    row = db.scalar(select(SystemEvent).where(SystemEvent.component == PREFIX + name[:20]))
    now = now or datetime.now(timezone.utc)
    if row is None:
        db.add(SystemEvent(component=PREFIX + name[:20], level="INFO", message=message[:500], created_at=now))
    else:
        row.message, row.created_at = message[:500], now
    db.commit()


def last_beats(db: Session) -> dict[str, dict]:
    rows = db.scalars(select(SystemEvent).where(SystemEvent.component.like(PREFIX + "%")))
    return {r.component[len(PREFIX):]: {"at": r.created_at.isoformat(), "message": r.message} for r in rows}
