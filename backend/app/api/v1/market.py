"""Market Watch: per-user watchlist with latest price, freshness and today's range from stored candles."""
import re
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal as D

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.config import get_settings
from app.database.session import get_db
from app.execution.prices import price_source
from app.market_data.sessions import IST
from app.models import Instrument, MarketCandle, User, WatchlistItem
from app.services import risk_service

router = APIRouter(prefix="/market", tags=["market"])
MAX_ITEMS = 50


class WatchIn(BaseModel):
    exchange: str = Field(pattern="^(NSE|BSE)$")
    symbol: str = Field(pattern=r"^[A-Za-z0-9&\-]{1,64}$")


def _today_range(db: Session, ins: Instrument):
    start = datetime.combine(datetime.now(IST).date(), time.min, IST).astimezone(timezone.utc)
    rows = list(db.scalars(select(MarketCandle).where(MarketCandle.instrument_id == ins.id, MarketCandle.timeframe == "1m",
                                                       MarketCandle.ts >= start, MarketCandle.ts < start + timedelta(days=1)).order_by(MarketCandle.ts)))
    if not rows:
        return None
    return rows[0].open, max(r.high for r in rows), min(r.low for r in rows)


@router.get("/watchlist")
def watchlist(user: User = Depends(current_user), db: Session = Depends(get_db)):
    st = get_settings()
    limit = risk_service.get_settings(db, user).stale_price_seconds or 10
    src = price_source(db)
    items = db.execute(select(WatchlistItem, Instrument).join(Instrument, Instrument.id == WatchlistItem.instrument_id)
                       .where(WatchlistItem.user_id == user.id).order_by(Instrument.exchange, Instrument.symbol)).all()
    out = []
    for _, i in items:
        px = src.get(i.broker_token)
        rng = _today_range(db, i)
        last = px[0] if px else None
        chg = (last - rng[0]) if (last is not None and rng) else None
        out.append({"exchange": i.exchange, "symbol": i.symbol, "name": i.name, "token": i.broker_token,
                    "price": str(last) if last is not None else None, "age_s": round(px[1], 1) if px else None,
                    "stale": px is None or px[1] > limit,
                    "day_open": str(rng[0]) if rng else None, "day_high": str(rng[1]) if rng else None, "day_low": str(rng[2]) if rng else None,
                    "change": str(chg) if chg is not None else None,
                    "change_pct": round(float(chg / rng[0] * 100), 2) if chg is not None and rng[0] else None})
    return {"items": out, "stale_after_s": limit, "simulated": st.is_simulated,
            "note": ("Demo prices from the built-in simulator." if st.is_simulated else
                     "Prices come from the live market worker. Change is measured from today's first stored 1-minute candle, not the previous close.")}


@router.post("/watchlist", status_code=201)
def add(b: WatchIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ins = db.scalar(select(Instrument).where(Instrument.exchange == b.exchange, Instrument.symbol == b.symbol.upper()))
    if ins is None:
        raise HTTPException(404, f"{b.exchange}:{b.symbol.upper()} not found; sync instruments on the Broker Connection page")
    have = list(db.scalars(select(WatchlistItem).where(WatchlistItem.user_id == user.id)))
    if any(w.instrument_id == ins.id for w in have):
        raise HTTPException(409, "already on your watchlist")
    if len(have) >= MAX_ITEMS:
        raise HTTPException(409, f"watchlist is limited to {MAX_ITEMS} instruments")
    db.add(WatchlistItem(user_id=user.id, instrument_id=ins.id))
    db.commit()
    return {"exchange": ins.exchange, "symbol": ins.symbol}


@router.delete("/watchlist/{exchange}/{symbol}")
def remove(exchange: str, symbol: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not re.fullmatch(r"[A-Za-z0-9&\-]{1,64}", symbol):
        raise HTTPException(422, "bad symbol")
    ins = db.scalar(select(Instrument).where(Instrument.exchange == exchange.upper(), Instrument.symbol == symbol.upper()))
    w = db.scalar(select(WatchlistItem).where(WatchlistItem.user_id == user.id, WatchlistItem.instrument_id == ins.id)) if ins else None
    if w is None:
        raise HTTPException(404, "not on your watchlist")
    db.delete(w)
    db.commit()
    return {"removed": True}
