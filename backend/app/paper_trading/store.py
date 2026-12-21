"""Paper trade persistence. Writes ONLY to paper_trades (never orders/trades)."""
import uuid
from datetime import datetime

from sqlalchemy.orm import Session

from app.models import PaperTrade


def save_open(db: Session, trade_id: uuid.UUID, version_id, instrument_id, qty: int, entry_price, ts: datetime) -> None:
    db.merge(PaperTrade(id=trade_id, strategy_version_id=version_id, instrument_id=instrument_id, side="BUY",
                        quantity=qty, entry_price=entry_price, status="open", opened_at=ts))
    db.commit()


def save_close(db: Session, trade_id: uuid.UUID, exit_price, pnl, ts: datetime) -> None:
    t = db.get(PaperTrade, trade_id)
    if t:
        t.exit_price, t.pnl, t.status, t.closed_at = exit_price, pnl, "closed", ts
        db.commit()
