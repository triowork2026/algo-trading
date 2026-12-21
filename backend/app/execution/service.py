"""Order execution + reconciliation.

Order of checks for every order: idempotency -> compliance gate -> risk engine -> persist PENDING -> broker.
- A timeout is NEVER retried: the outcome is UNKNOWN, we look the order up by tag, and if it is not seen it stays UNKNOWN
  for the operator (not seen != not placed).
- A successful submit is not a fill: status moves only via broker status polling / postback-triggered re-fetch.
- Broker truth wins: positions are reconciled from the broker; every discrepancy is logged."""
import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal as D

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.brokers.base import BrokerAdapter, BrokerError, BrokerTimeout, OrderInfo, OrderRequest
from app.core.config import Settings, get_settings
from app.execution import compliance
from app.execution.prices import PriceStore, prices as global_prices
from app.market_data.sessions import IST, MarketCalendar
from app.models import (AuditLog, BrokerAccount, ExecutionLog, Instrument, Order, OrderEvent, Position, SystemEvent,
                        Trade, TradeSignal, User)
from app.risk.engine import OrderIntent, RiskContext, validate
from app.services import risk_service

log = logging.getLogger(__name__)
TERMINAL = {"FILLED", "REJECTED", "CANCELLED"}
ACTIVE = ("PENDING", "SUBMITTED", "OPEN", "PARTIAL", "UNKNOWN")


class ExecutionBlocked(Exception):
    def __init__(self, stage: str, codes: list[str], message: str):
        super().__init__(message)
        self.stage, self.codes = stage, codes


class ExecutionService:
    def __init__(self, db: Session, broker: BrokerAdapter, *, settings: Settings | None = None,
                 calendar: MarketCalendar | None = None, price_store: PriceStore | None = None, clock=None):
        self.db, self.broker = db, broker
        self.settings = settings or get_settings()
        self.cal = calendar or MarketCalendar()
        self.prices = price_store or global_prices
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.target = compliance.target_of(broker)

    # ------------------------------------------------------------ helpers
    def _event(self, order: Order, kind: str, **payload) -> None:
        self.db.add(OrderEvent(order_id=order.id, event_type=kind, payload=payload))

    def _log(self, order: Order | None, stage: str, outcome: str, **detail) -> None:
        self.db.add(ExecutionLog(order_id=order.id if order else None, stage=stage, outcome=outcome, detail=detail))

    async def ensure_account(self, user: User) -> BrokerAccount:
        """Authenticate and verify account identity before any trading."""
        await self.broker.authenticate()
        prof = await self.broker.get_profile()
        acc = self.db.scalar(select(BrokerAccount).where(BrokerAccount.broker == self.broker.name,
                                                         BrokerAccount.client_id == prof.client_id))
        if acc is None:
            acc = BrokerAccount(user_id=user.id, broker=self.broker.name, client_id=prof.client_id, identity_verified=True)
            self.db.add(acc)
        acc.identity_verified = True
        self.db.commit()
        return acc

    def held_qty(self, acc: BrokerAccount, instrument_id) -> int:
        p = self.db.scalar(select(Position).where(Position.broker_account_id == acc.id, Position.instrument_id == instrument_id))
        return p.quantity if p else 0

    def _context(self, acc: BrokerAccount, ins: Instrument, now: datetime, key: str, healthy: bool) -> RiskContext:
        pos = list(self.db.scalars(select(Position).where(Position.broker_account_id == acc.id, Position.quantity > 0)))
        tok = {i.id: i.broker_token for i in self.db.scalars(select(Instrument).where(Instrument.id.in_([p.instrument_id for p in pos])))} if pos else {}

        def mark(p: Position) -> D:
            v = self.prices.get(tok.get(p.instrument_id, ""))
            return v[0] if v else p.avg_price
        unreal = sum(((mark(p) - p.avg_price) * p.quantity for p in pos), D(0))
        today = now.astimezone(IST).date()
        realized = sum((t.realized_pnl for t in self.db.scalars(select(Trade).join(Order, Order.id == Trade.order_id)
                        .where(Order.broker_account_id == acc.id)) if t.executed_at.astimezone(IST).date() == today), D(0))
        v = self.prices.get(ins.broker_token)
        recent = [(o.idempotency_key, o.side, o.quantity, o.created_at) for o in self.db.scalars(
            select(Order).where(Order.broker_account_id == acc.id, Order.instrument_id == ins.id)
            .order_by(Order.created_at.desc()).limit(20))]
        return RiskContext(
            now=now, calendar=self.cal, held_qty=self.held_qty(acc, ins.id), open_positions=len(pos),
            capital_in_use=sum((p.avg_price * p.quantity for p in pos), D(0)),
            exposure=sum((mark(p) * p.quantity for p in pos), D(0)), daily_pnl=realized + unreal,
            price_age_s=v[1] if v else None, broker_healthy=healthy,
            seen_keys={k for (k,) in self.db.execute(select(Order.idempotency_key).where(Order.broker_account_id == acc.id))},
            recent_orders=recent)

    def preview(self, user: User, acc: BrokerAccount, ins: Instrument, side: str, quantity: int, price: D | None,
                key: str, mode: str) -> dict:
        """Dry run of gate + risk. No side effects."""
        rs = risk_service.get_settings(self.db, user)
        gate = compliance.check(rs.compliance, self.settings, self.target, mode)
        now = self.clock()
        ltp = self.prices.get(ins.broker_token)
        ref = price or (ltp[0] if ltp else D(1))
        ctx = self._context(acc, ins, now, key, healthy=True)
        ctx.seen_keys.discard(key)  # a dry run must not flag its own key
        d = validate(risk_service.to_limits(rs), OrderIntent(ins.exchange, ins.symbol, side, quantity, ref, key), ctx)
        return {"target": self.target, "gate": {"allowed": gate.allowed, "missing": gate.missing},
                "risk": {"approved": d.approved, "violations": [{"code": v.code, "msg": v.msg} for v in d.violations]},
                "reference_price": str(ref), "price_known": ltp is not None, "price_age_s": ltp[1] if ltp else None,
                "can_submit": gate.allowed and d.approved}

    # ------------------------------------------------------------ submit
    async def submit(self, user: User, ins: Instrument, side: str, quantity: int, *, key: str, source: str,
                     order_type: str = "MARKET", price: D | None = None, signal: TradeSignal | None = None,
                     product: str = "CNC") -> Order:
        existing = self.db.scalar(select(Order).where(Order.idempotency_key == key))
        if existing:
            return existing  # idempotent: same key never reaches the broker twice
        mode = "auto" if source == "auto" else "manual"
        rs = risk_service.get_settings(self.db, user)
        gate = compliance.check(rs.compliance, self.settings, self.target, mode)
        if not gate.allowed:
            self._log(None, "compliance", "blocked", missing=gate.missing, key=key)
            self.db.add(AuditLog(user_id=user.id, action="order_blocked_compliance", detail={"missing": gate.missing, "key": key}))
            self.db.commit()
            raise ExecutionBlocked("compliance", ["COMPLIANCE_GATE"], "compliance gate: " + "; ".join(gate.missing))
        try:
            acc = await self.ensure_account(user)  # identity verified before trading
            healthy = True
        except BrokerError as e:
            raise ExecutionBlocked("broker", ["BROKER_UNHEALTHY"], f"broker not usable: {e}") from None
        now = self.clock()
        ltp = self.prices.get(ins.broker_token)
        ref = price if (order_type == "LIMIT" and price) else (ltp[0] if ltp else D(1))
        d = validate(risk_service.to_limits(rs), OrderIntent(ins.exchange, ins.symbol, side, quantity, ref, key),
                     self._context(acc, ins, now, key, healthy))
        if not d.approved:
            self._log(None, "risk", "blocked", codes=d.codes, key=key, source=source)
            self.db.commit()
            raise ExecutionBlocked("risk", d.codes, "; ".join(v.msg for v in d.violations))

        order = Order(idempotency_key=key, broker_account_id=acc.id, instrument_id=ins.id, signal_id=signal.id if signal else None,
                      side=side, order_type=order_type, quantity=quantity, price=price if order_type == "LIMIT" else None,
                      status="PENDING")
        self.db.add(order)
        try:
            self.db.flush()
        except IntegrityError:  # concurrent request with the same key won the race
            self.db.rollback()
            return self.db.scalar(select(Order).where(Order.idempotency_key == key))
        self._event(order, "created", source=source, target=self.target)
        self._log(order, "risk", "approved", source=source, target=self.target)
        self.db.commit()  # persisted BEFORE contacting the broker: a crash leaves a trace to reconcile

        try:
            oid = await self.broker.place_order(OrderRequest(ins.broker_token, ins.exchange, side, quantity, order_type,
                                                             price, product, tag=key))
        except BrokerTimeout as e:
            order.status = "UNKNOWN"
            self._event(order, "submit_timeout", error=str(e)[:200])
            self.db.commit()
            await self._recover_unknown(order)  # look it up; never resend
            return order
        except BrokerError as e:
            order.status = "REJECTED"
            self._event(order, "rejected", reason=str(e)[:300])
            self._log(order, "submit", "rejected", reason=str(e)[:300])
            self.db.commit()
            return order
        order.broker_order_id, order.status = oid, "SUBMITTED"
        self._event(order, "submitted", broker_order_id=oid)
        self._log(order, "submit", "ok", broker_order_id=oid)
        self.db.commit()
        try:
            await self.sync_order(order)  # accepted != filled: learn the real status
        except BrokerError:
            pass
        return order

    async def _recover_unknown(self, order: Order) -> None:
        try:
            found = await self.broker.find_order_by_tag(order.idempotency_key)
        except BrokerError as e:
            self._event(order, "recover_failed", error=str(e)[:200])
            self.db.commit()
            return
        if found:
            order.broker_order_id = found.broker_order_id
            self._event(order, "recovered_by_tag", broker_order_id=found.broker_order_id)
            self.db.commit()
            await self.sync_order(order, info=found)
        else:
            self._event(order, "unresolved", note="not seen in broker order book; NOT proof it was not placed")
            self.db.add(SystemEvent(component="execution", level="WARN",
                                    message=f"order {order.id} outcome unknown after timeout; operator review required"))
            self.db.commit()

    # ------------------------------------------------------------ sync / fills
    async def sync_order(self, order: Order, info: OrderInfo | None = None) -> Order:
        if order.status in TERMINAL or not order.broker_order_id:
            return order
        info = info or await self.broker.get_order_status(order.broker_order_id)
        if info.status == "UNKNOWN":
            self._event(order, "unknown_broker_status", raw=info.raw)
            self.db.commit()
            return order
        delta = max(info.filled_quantity - order.filled_quantity, 0)
        if delta:
            old_q, old_avg = order.filled_quantity, order.avg_fill_price or D(0)
            new_avg = info.avg_price or old_avg
            fill_px = new_avg if old_q == 0 else (new_avg * info.filled_quantity - old_avg * old_q) / delta
            self._apply_fill(order, delta, fill_px)
            order.filled_quantity, order.avg_fill_price = info.filled_quantity, new_avg
        if info.status != order.status:
            self._event(order, "status", old=order.status, new=info.status, filled=info.filled_quantity,
                        oms=info.raw.get("omsErrorDescription"))
            order.status = info.status
        self.db.commit()
        return order

    def _apply_fill(self, order: Order, qty: int, px: D) -> None:
        pos = self.db.scalar(select(Position).where(Position.broker_account_id == order.broker_account_id,
                                                    Position.instrument_id == order.instrument_id))
        if pos is None:
            pos = Position(broker_account_id=order.broker_account_id, instrument_id=order.instrument_id, quantity=0,
                           avg_price=D(0), realized_pnl=D(0))
            self.db.add(pos)
        realized = D(0)
        if order.side == "BUY":
            tot = pos.quantity + qty
            pos.avg_price = (pos.avg_price * pos.quantity + px * qty) / tot
            pos.quantity = tot
        else:
            sell = min(qty, pos.quantity)
            realized = (px - pos.avg_price) * sell
            pos.quantity -= sell
            pos.realized_pnl += realized
            if pos.quantity == 0:
                pos.avg_price = D(0)
        self.db.add(Trade(order_id=order.id, side=order.side, quantity=qty, price=px, realized_pnl=realized,
                          executed_at=self.clock()))
        self._event(order, "fill", qty=qty, price=str(px), realized=str(realized))

    # ------------------------------------------------------------ operator actions
    async def cancel(self, order: Order) -> Order:
        if order.status in TERMINAL or not order.broker_order_id:
            raise ExecutionBlocked("cancel", ["NOT_CANCELLABLE"], f"order is {order.status} / has no broker order id")
        try:
            await self.broker.cancel_order(order.broker_order_id)
            self._event(order, "cancel_requested")
        except BrokerTimeout:
            self._event(order, "cancel_timeout")  # outcome unknown: status will come from sync
        self.db.commit()
        await self.sync_order(order)
        return order

    def resolve_unknown(self, user: User, order: Order, outcome: str, broker_order_id: str | None = None) -> Order:
        """Operator decision after checking the broker's own app/console for an UNKNOWN order."""
        if order.status != "UNKNOWN":
            raise ExecutionBlocked("resolve", ["NOT_UNKNOWN"], "only UNKNOWN orders can be resolved manually")
        if outcome == "not_placed":
            order.status = "CANCELLED"
            self._event(order, "operator_confirmed_not_placed", user=str(user.id))
        elif outcome == "placed" and broker_order_id:
            if self.db.scalar(select(Order).where(Order.broker_order_id == broker_order_id)):
                raise ExecutionBlocked("resolve", ["ALREADY_LINKED"], "that broker order id is already linked to a local order")
            order.broker_order_id = broker_order_id
            order.status = "SUBMITTED"
            self._event(order, "operator_linked_broker_order", broker_order_id=broker_order_id, user=str(user.id))
        else:
            raise ExecutionBlocked("resolve", ["BAD_OUTCOME"], "outcome must be 'not_placed' or 'placed' with broker_order_id")
        self.db.add(AuditLog(user_id=user.id, action="order_unknown_resolved", detail={"order": str(order.id), "outcome": outcome}))
        self.db.commit()
        return order

    # ------------------------------------------------------------ reconciliation
    async def reconcile_orders(self, limit: int = 100) -> dict:
        synced = recovered = errors = 0
        for o in self.db.scalars(select(Order).where(Order.status.in_(ACTIVE)).order_by(Order.created_at).limit(limit)):
            try:
                if o.status == "UNKNOWN" and not o.broker_order_id:
                    before = o.status
                    await self._recover_unknown(o)
                    recovered += o.status != before or bool(o.broker_order_id)
                elif o.broker_order_id:
                    await self.sync_order(o)
                    synced += 1
            except BrokerError as e:
                errors += 1
                self._event(o, "sync_failed", error=str(e)[:200])
                self.db.commit()
        return {"synced": synced, "recovered": recovered, "errors": errors}

    async def reconcile_positions(self, user: User) -> dict:
        """Broker is the source of truth. Differences are logged and the local copy is corrected."""
        acc = await self.ensure_account(user)
        broker_pos = {p.broker_token: p for p in await self.broker.get_positions()}
        local = {p.instrument_id: p for p in self.db.scalars(select(Position).where(Position.broker_account_id == acc.id))}
        by_token: dict[str, list[Instrument]] = {}
        for i in self.db.scalars(select(Instrument)):
            by_token.setdefault(i.broker_token, []).append(i)
        discrepancies, skipped = [], []
        seen = set()
        for tok, bp in broker_pos.items():
            cands = by_token.get(tok, [])
            if len(cands) != 1:
                skipped.append({"token": tok, "reason": "unknown or ambiguous instrument; sync instruments first"})
                continue
            ins = cands[0]
            seen.add(ins.id)
            lp = local.get(ins.id)
            if lp is None or lp.quantity != bp.quantity or lp.avg_price != bp.avg_price:
                discrepancies.append({"symbol": f"{ins.exchange}:{ins.symbol}", "local": lp.quantity if lp else 0, "broker": bp.quantity})
                if lp is None:
                    lp = Position(broker_account_id=acc.id, instrument_id=ins.id, quantity=0, avg_price=D(0), realized_pnl=D(0))
                    self.db.add(lp)
                lp.quantity, lp.avg_price = bp.quantity, bp.avg_price
            lp.reconciled_at = self.clock()
        skipped_tokens = {x["token"] for x in skipped}
        token_of = {i.id: i.broker_token for cs in by_token.values() for i in cs}
        for iid, lp in local.items():
            # held locally but absent at the broker (and not merely unmatched): the broker wins
            if iid not in seen and lp.quantity != 0 and token_of.get(iid) not in skipped_tokens:
                discrepancies.append({"instrument_id": str(iid), "local": lp.quantity, "broker": 0})
                lp.quantity, lp.avg_price, lp.reconciled_at = 0, D(0), self.clock()
        if discrepancies or skipped:
            self.db.add(SystemEvent(component="reconcile", level="WARN",
                                    message=f"position reconciliation: {len(discrepancies)} corrected, {len(skipped)} skipped"))
            self.db.add(AuditLog(user_id=user.id, action="positions_reconciled", detail={"discrepancies": discrepancies, "skipped": skipped}))
        self.db.commit()
        return {"discrepancies": discrepancies, "skipped": skipped}
