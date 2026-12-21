"""Auto-mode: strategy signal -> execution engine (compliance gate + risk engine inside submit)."""
import logging
import uuid
from decimal import Decimal as D

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.brokers.base import BrokerError
from app.execution import protection as prot, trailing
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


def protection_for(db: Session, svc: ExecutionService, ins: Instrument, signal: TradeSignal) -> tuple[D | None, D | None]:
    """Stop/target prices for a BUY signal from the strategy's stop_loss_pct/target_pct (None, None if it has neither)."""
    if signal.side != "BUY":
        return None, None
    cfg = db.get(StrategyVersion, signal.strategy_version_id).config
    sl, tp = cfg.get("stop_loss_pct"), cfg.get("target_pct")
    if not sl and not tp:
        return None, None
    ref = svc.prices.get(ins.broker_token)
    if ref is None:
        raise ExecutionBlocked("protect", ["NO_PRICE"], "no live price to place the stop-loss/target from")
    if not (sl and tp):
        raise ExecutionBlocked("protect", ["BAD_PROTECTION"], "both stop_loss_pct and target_pct are required")
    return prot.protection_prices(ref[0], sl, tp, ins.tick_size)


def trail_jump_for(db: Session, svc: ExecutionService, ins: Instrument, signal: TradeSignal) -> D | None:
    """Rupee trailing step for a BUY signal whose strategy has trailing_stop_pct (None otherwise). Same reference price as protection_for."""
    if signal.side != "BUY":
        return None
    cfg = db.get(StrategyVersion, signal.strategy_version_id).config
    pct = cfg.get("trailing_stop_pct")
    ref = svc.prices.get(ins.broker_token)
    if not pct or ref is None:
        return None
    return trailing.jump_for(ref[0], pct, ins.tick_size)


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
            stop, target = protection_for(self.db, self.svc, ins, sig)
            jump = trail_jump_for(self.db, self.svc, ins, sig) if stop is not None else None
            await self.svc.submit(self.user, ins, sig.side, qty, key=dedupe_key, source="auto", signal=sig,
                                  stop_price=stop, target_price=target, trail_jump=jump)
            sig.status = "submitted"
        except ExecutionBlocked as e:
            sig.status = "blocked"
            sig.reason = {**sig.reason, "blocked": {"stage": e.stage, "codes": e.codes, "message": str(e)}}
            log.warning("auto signal %s blocked: %s", signal_id, e)
        except BrokerError as e:
            sig.status = "error"
            sig.reason = {**sig.reason, "error": str(e)[:200]}
        self.db.commit()
