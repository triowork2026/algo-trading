"""Auto-mode: strategy signal -> execution engine (compliance gate + risk engine inside submit)."""
import logging
import uuid
from decimal import Decimal as D

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.brokers.base import BrokerError
from app.execution.service import ExecutionBlocked, ExecutionService
from app.models import Instrument, StrategyVersion, TradeSignal, User
from app.services import risk_service

log = logging.getLogger(__name__)


def quantity_for(db: Session, user: User, svc: ExecutionService, ins: Instrument, signal: TradeSignal, held: int) -> int:
    """SELL = whole held position. BUY = strategy sizing (fixed qty, or % of the client's maximum capital)."""
    if signal.side == "SELL":
        return held
    v = db.get(StrategyVersion, signal.strategy_version_id)
    sz = v.config["position_sizing"]
    if sz["mode"] == "fixed_qty":
        return int(sz["value"])
    ref = svc.prices.get(ins.broker_token)
    if ref is None:
        return 0  # no price => cannot size => nothing is sent
    cap = risk_service.get_settings(db, user).max_capital
    return int(cap * D(str(sz["value"])) / 100 / ref[0])


class AutoExecutor:
    def __init__(self, db: Session, svc: ExecutionService, user: User):
        self.db, self.svc, self.user = db, svc, user

    async def handle(self, signal_id: uuid.UUID, dedupe_key: str) -> None:
        sig = self.db.get(TradeSignal, signal_id)
        ins = self.db.get(Instrument, sig.instrument_id)
        acc = await self.svc.ensure_account(self.user)
        qty = quantity_for(self.db, self.user, self.svc, ins, sig, self.svc.held_qty(acc, ins.id))
        try:
            if qty <= 0:
                raise ExecutionBlocked("sizing", ["NO_QUANTITY"], "quantity resolves to zero")
            await self.svc.submit(self.user, ins, sig.side, qty, key=dedupe_key, source="auto", signal=sig)
            sig.status = "submitted"
        except ExecutionBlocked as e:
            sig.status = "blocked"
            sig.reason = {**sig.reason, "blocked": {"stage": e.stage, "codes": e.codes, "message": str(e)}}
            log.warning("auto signal %s blocked: %s", signal_id, e)
        except BrokerError as e:
            sig.status = "error"
            sig.reason = {**sig.reason, "error": str(e)[:200]}
        self.db.commit()
