from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.database.session import get_db
from app.models import Instrument, PaperTrade, User

router = APIRouter(prefix="/paper-trading", tags=["paper-trading"])


@router.get("/summary")
def summary(user: User = Depends(current_user), db: Session = Depends(get_db)):
    closed = db.scalars(select(PaperTrade).where(PaperTrade.status == "closed")).all()
    wins = [t for t in closed if t.pnl is not None and t.pnl > 0]
    return {"simulated": True, "open_trades": db.scalar(select(func.count()).select_from(PaperTrade).where(PaperTrade.status == "open")),
            "closed_trades": len(closed), "realized_pnl": str(sum((t.pnl or 0 for t in closed), 0)),
            "win_rate_pct": (len(wins) / len(closed) * 100) if closed else 0.0}


@router.get("/trades")
def trades(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
           user: User = Depends(current_user), db: Session = Depends(get_db)):
    total = db.scalar(select(func.count()).select_from(PaperTrade))
    q = (select(PaperTrade, Instrument).join(Instrument, Instrument.id == PaperTrade.instrument_id)
         .order_by(PaperTrade.opened_at.desc()).offset((page - 1) * page_size).limit(page_size))
    return {"total": total, "simulated": True, "items": [
        {"id": str(t.id), "symbol": f"{i.exchange}:{i.symbol}", "side": t.side, "quantity": t.quantity,
         "entry_price": str(t.entry_price), "exit_price": str(t.exit_price) if t.exit_price is not None else None,
         "pnl": str(t.pnl) if t.pnl is not None else None, "status": t.status,
         "opened_at": t.opened_at.isoformat(), "closed_at": t.closed_at.isoformat() if t.closed_at else None}
        for t, i in db.execute(q)]}
