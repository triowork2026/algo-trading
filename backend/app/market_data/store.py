import uuid

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.market_data.candles import Candle
from app.models import MarketCandle


def save_candle(db: Session, instrument_id: uuid.UUID, tf: str, c: Candle) -> bool:
    """Idempotent insert of a COMPLETE candle (unique on instrument/timeframe/ts). Returns True if inserted."""
    if not c.complete:
        raise ValueError("refusing to persist an incomplete candle")
    stmt = insert(MarketCandle).values(
        id=uuid.uuid4(), instrument_id=instrument_id, timeframe=tf, ts=c.start, open=c.open,
        high=c.high, low=c.low, close=c.close, volume=c.volume).on_conflict_do_nothing(
        index_elements=["instrument_id", "timeframe", "ts"]).returning(MarketCandle.id)
    inserted = db.execute(stmt).first() is not None
    db.commit()
    return inserted
