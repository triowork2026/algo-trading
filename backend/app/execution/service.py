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

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.brokers.base import BrokerAdapter, BrokerError, BrokerTimeout, LegInfo, OrderInfo, OrderRequest
from app.core.config import Settings, get_settings
from app.execution import compliance
from app.execution import protection as prot
from app.execution.prices import PriceStore, price_source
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
        self.prices = price_store or price_source(db)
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
                key: str, mode: str, stop_price: D | None = None, target_price: D | None = None,
                trail_jump: D | None = None) -> dict:
        """Dry run of gate + risk (+ protective-order sanity). No side effects."""
        rs = risk_service.get_settings(self.db, user)
        gate = compliance.check(rs.compliance, self.settings, self.target, mode)
        now = self.clock()
        ltp = self.prices.get(ins.broker_token)
        ref = price or (ltp[0] if ltp else D(1))
        ctx = self._context(acc, ins, now, key, healthy=True)
        ctx.seen_keys.discard(key)  # a dry run must not flag its own key
        d = validate(risk_service.to_limits(rs), OrderIntent(ins.exchange, ins.symbol, side, quantity, ref, key), ctx)
        problems: list[str] = []
        if stop_price is not None or target_price is not None:
            if not self.broker.supports_brackets:
                problems.append("this broker environment cannot hold protective orders (Dhan sandbox has no Super Orders)")
            problems += prot.validate_protection(side, ref, stop_price, target_price)
            problems += prot.validate_trailing(ref, stop_price, target_price, trail_jump)
        elif trail_jump is not None:
            problems.append("a trailing stop needs a stop-loss and a target")
        return {"target": self.target, "gate": {"allowed": gate.allowed, "missing": gate.missing},
                "risk": {"approved": d.approved, "violations": [{"code": v.code, "msg": v.msg} for v in d.violations]},
                "protection_problems": problems,
                "reference_price": str(ref), "price_known": ltp is not None, "price_age_s": ltp[1] if ltp else None,
                "can_submit": gate.allowed and d.approved and not problems}

    # ------------------------------------------------------------ submit
    async def submit(self, user: User, ins: Instrument, side: str, quantity: int, *, key: str, source: str,
                     order_type: str = "MARKET", price: D | None = None, signal: TradeSignal | None = None,
                     product: str = "CNC", stop_price: D | None = None, target_price: D | None = None,
                     trail_jump: D | None = None) -> Order:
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
        protect = stop_price is not None or target_price is not None
        if protect:
            order_type, price, stop_price, target_price, trail_jump = self._prepare_protection(ins, side, order_type, price, stop_price, target_price, trail_jump)
        elif trail_jump is not None:
            raise ExecutionBlocked("protect", ["BAD_PROTECTION"], "a trailing stop needs a stop-loss and a target")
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
                      status="PENDING", stop_price=stop_price, target_price=target_price, trail_jump=trail_jump,
                      protection="pending" if protect else "none", legs={})
        self.db.add(order)
        try:
            self.db.flush()
        except IntegrityError:  # concurrent request with the same key won the race
            self.db.rollback()
            return self.db.scalar(select(Order).where(Order.idempotency_key == key))
        self._event(order, "created", source=source, target=self.target)
        self._log(order, "risk", "approved", source=source, target=self.target)
        self.db.commit()  # persisted BEFORE contacting the broker: a crash leaves a trace to reconcile

        released: list[Order] = []
        if side == "SELL":   # never leave a stop/target leg alive that could sell the same shares again
            try:
                released = await self._release_protection(acc, ins)
            except ExecutionBlocked as e:
                order.status = "CANCELLED"
                self._event(order, "not_sent", reason=str(e)[:300])
                self.db.commit()
                raise
        req = OrderRequest(ins.broker_token, ins.exchange, side, quantity, order_type, price, product, tag=key)
        try:
            oid = await (self.broker.place_bracket(req, stop_price, target_price, trail_jump) if protect else self.broker.place_order(req))
        except BrokerTimeout as e:
            order.status = "UNKNOWN"
            self._event(order, "submit_timeout", error=str(e)[:200])
            self._flag_unprotected(released, "exit order outcome unknown after its protective legs were cancelled")
            self.db.commit()
            await self._recover_unknown(order)  # look it up; never resend
            return order
        except BrokerError as e:
            order.status = "REJECTED"
            if protect:
                order.protection = "none"
            self._event(order, "rejected", reason=str(e)[:300])
            self._log(order, "submit", "rejected", reason=str(e)[:300])
            self._flag_unprotected(released, "exit order was rejected after its protective legs were cancelled")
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
            try:
                await self.sync_order(order, info=found)
            except BrokerError as e:
                self._event(order, "sync_failed", error=str(e)[:200])
                self.db.commit()
        else:
            self._event(order, "unresolved", note="not seen in broker order book; NOT proof it was not placed")
            self.db.add(SystemEvent(component="execution", level="WARN",
                                    message=f"order {order.id} outcome unknown after timeout; operator review required"))
            self.db.commit()

    # ------------------------------------------------------------ sync / fills
    async def sync_order(self, order: Order, info: OrderInfo | None = None) -> Order:
        if (order.status in TERMINAL and order.protection not in prot.LIVE) or not order.broker_order_id:
            return order
        if order.protection != "none":
            return await self._sync_bracket(order)
        info = info or await self.broker.get_order_status(order.broker_order_id)
        if not self._apply_info(order, info):
            return order
        self.db.commit()
        return order

    def _apply_info(self, order: Order, info: OrderInfo) -> bool:
        """Apply the entry-order state from the broker. False if the broker status was not understood."""
        if info.status == "UNKNOWN":
            self._event(order, "unknown_broker_status", raw=info.raw)
            self.db.commit()
            return False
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
        return True

    # ------------------------------------------------------------ protective (bracket) orders
    def _prepare_protection(self, ins, side, order_type, price, stop, target, trail_jump=None):
        if not self.broker.supports_brackets:
            raise ExecutionBlocked("protect", ["NO_BRACKET_SUPPORT"],
                                   "this broker environment cannot hold protective orders; nothing was sent (the Dhan sandbox has no Super Orders)")
        if order_type == "MARKET":   # brackets need a limit entry: use a marketable limit with bounded slippage
            ltp = self.prices.get(ins.broker_token)
            if ltp is None:
                raise ExecutionBlocked("protect", ["NO_PRICE"], "no live price to build the bracket entry from")
            order_type, price = "LIMIT", prot.marketable_limit(ltp[0], ins.tick_size, self.settings.bracket_entry_buffer_pct)
        if price is None:
            raise ExecutionBlocked("protect", ["NO_PRICE"], "a bracket entry needs a price")
        stop = prot.quantize(stop, ins.tick_size) if stop is not None else None
        target = prot.quantize(target, ins.tick_size) if target is not None else None
        trail_jump = prot.quantize(trail_jump, ins.tick_size) if trail_jump is not None else None
        problems = prot.validate_protection(side, price, stop, target) + prot.validate_trailing(price, stop, target, trail_jump)
        if problems:
            raise ExecutionBlocked("protect", ["BAD_PROTECTION"], "; ".join(problems))
        return order_type, price, stop, target, trail_jump

    def _held_for(self, order: Order) -> int:
        p = self.db.scalar(select(Position).where(Position.broker_account_id == order.broker_account_id,
                                                  Position.instrument_id == order.instrument_id))
        return p.quantity if p else 0

    async def _sync_bracket(self, order: Order) -> Order:
        b = await self.broker.get_bracket(order.broker_order_id)
        if self._apply_info(order, b.entry):
            self._apply_legs(order, b.legs)
        self.db.commit()
        return order

    def _apply_legs(self, order: Order, legs: list[LegInfo]) -> None:
        prev, new = dict(order.legs or {}), {}
        for lg in legs:
            done = (prev.get(lg.name) or {}).get("filled", 0)
            delta = lg.filled_quantity - done
            if delta > 0:   # a protective leg executed at the broker: this is a SELL of our shares
                px, est = lg.avg_price, False
                if px is None:   # Dhan's leg details carry no fill price: record the leg's own level, flagged as an estimate
                    px = lg.price if lg.name == "TARGET_LEG" else lg.trigger_price
                    est = True
                if px is None:
                    px = order.avg_fill_price or D(0)
                self._apply_fill(order, delta, px, side="SELL", estimated=est, leg=lg.name)
            new[lg.name] = {"status": lg.status, "filled": lg.filled_quantity, "remaining": lg.remaining,
                            "price": str(lg.price) if lg.price is not None else None,
                            "trigger": str(lg.trigger_price) if lg.trigger_price is not None else None}
        order.legs = new
        by = {lg.name: lg for lg in legs}
        old = order.protection
        if by.get("TARGET_LEG") and by["TARGET_LEG"].status == "FILLED":
            state = "target_hit"
        elif by.get("STOP_LOSS_LEG") and by["STOP_LOSS_LEG"].status == "FILLED":
            state = "stop_hit"
        elif order.status in ("REJECTED", "CANCELLED") and order.filled_quantity == 0:
            state = "cancelled"
        elif any(lg.status in ("OPEN", "PARTIAL") for lg in legs):
            state = "active" if order.filled_quantity > 0 else "pending"
        elif order.filled_quantity > 0 and self._held_for(order) > 0 and old != "cancelled":
            state = "unprotected"
        else:
            state = "cancelled" if order.filled_quantity > 0 else old
        if state != old:
            order.protection = state
            self._event(order, "protection", old=old, new=state)
            if state == "unprotected":
                self.db.add(SystemEvent(component="execution", level="ERROR",
                                        message=f"UNPROTECTED position: order {order.id} lost its stop-loss/target legs at the broker; act now"))

    def _flag_unprotected(self, orders: list[Order], why: str) -> None:
        for o in orders:
            o.protection = "unprotected"
            self._event(o, "protection", old="cancelled", new="unprotected", why=why)
            self.db.add(SystemEvent(component="execution", level="ERROR", message=f"UNPROTECTED position (order {o.id}): {why}"))

    async def cancel_protection(self, order: Order) -> None:
        """Cancel both protective legs. Fails closed: if a leg may still be live, raises and changes nothing else."""
        for name, lg in dict(order.legs or {}).items():
            if lg.get("status") in ("OPEN", "PARTIAL"):
                try:
                    await self.broker.cancel_bracket_leg(order.broker_order_id, name)
                except BrokerTimeout:
                    raise ExecutionBlocked("protect", ["CANCEL_UNCERTAIN"],
                                           f"could not confirm cancelling the {name}; check the broker before exiting") from None
                except BrokerError:
                    pass   # may already be filled/cancelled: the re-read below decides
        was = order.protection
        if was in ("pending", "active"):
            order.protection = "cancelled"   # intended state: stops the re-read below from raising a false UNPROTECTED alarm
        await self._sync_bracket(order)      # a leg that is somehow still live flips this back to active/pending
        if any(v.get("status") in ("OPEN", "PARTIAL") for v in (order.legs or {}).values()):
            raise ExecutionBlocked("protect", ["CANCEL_FAILED"], "a protective leg is still live at the broker; the exit was not sent")
        if was in ("pending", "active") and order.protection == "cancelled":
            self._event(order, "protection", old=was, new="cancelled", why="exit requested")
        self.db.commit()

    async def _release_protection(self, acc: BrokerAccount, ins: Instrument) -> list[Order]:
        live = list(self.db.scalars(select(Order).where(Order.broker_account_id == acc.id, Order.instrument_id == ins.id,
                                                        Order.protection.in_(("pending", "active")))))
        for o in live:
            await self.cancel_protection(o)
        return [o for o in live if o.protection == "cancelled"]

    def _apply_fill(self, order: Order, qty: int, px: D, *, side: str | None = None, estimated: bool = False, leg: str | None = None) -> None:
        side = side or order.side
        pos = self.db.scalar(select(Position).where(Position.broker_account_id == order.broker_account_id,
                                                    Position.instrument_id == order.instrument_id))
        if pos is None:
            pos = Position(broker_account_id=order.broker_account_id, instrument_id=order.instrument_id, quantity=0,
                           avg_price=D(0), realized_pnl=D(0))
            self.db.add(pos)
        realized = D(0)
        if side == "BUY":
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
        self.db.add(Trade(order_id=order.id, side=side, quantity=qty, price=px, realized_pnl=realized,
                          price_estimated=estimated, executed_at=self.clock()))
        self._event(order, "fill", qty=qty, price=str(px), realized=str(realized), side=side, leg=leg, estimated=estimated)

    # ------------------------------------------------------------ operator actions
    async def cancel(self, order: Order) -> Order:
        if order.status in TERMINAL or not order.broker_order_id:
            raise ExecutionBlocked("cancel", ["NOT_CANCELLABLE"], f"order is {order.status} / has no broker order id")
        try:
            if order.protection != "none":
                await self.broker.cancel_bracket_leg(order.broker_order_id, "ENTRY_LEG")
            else:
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

    # ------------------------------------------------------------ broker update hints (order-update stream)
    async def apply_hint(self, hint, user: User | None = None) -> dict:
        """A broker push said "something changed". Nothing in the hint is trusted: matching local orders are re-fetched from the
        broker REST API. Hints about orders we do not know (placed in the broker app) only trigger a position reconcile."""
        live = list(self.db.scalars(select(Order).where(or_(Order.status.in_(ACTIVE), Order.protection.in_(prot.LIVE)))))
        ids = {i for i in (hint.order_no, hint.algo_order_no) if i}
        corr = hint.correlation_id
        hit = [o for o in live if (o.broker_order_id and o.broker_order_id in ids)
               or (corr and self.broker.normalize_tag(o.idempotency_key) == corr)]
        if hint.super_order or hint.algo_order_no:   # a leg's own id is not stored locally: look at that instrument's live brackets
            tok = hint.security_id
            if tok:
                inst = {i.id for i in self.db.scalars(select(Instrument).where(Instrument.broker_token == tok))}
                hit += [o for o in live if o.protection in prot.LIVE and o.instrument_id in inst and o not in hit]
        synced = 0
        for o in hit:
            try:
                if o.status == "UNKNOWN" and not o.broker_order_id:
                    await self._recover_unknown(o)   # verify by tag lookup; never adopt an id from the push itself
                else:
                    await self.sync_order(o)
                synced += 1
            except BrokerError as e:
                self._event(o, "sync_failed", error=str(e)[:200])
                self.db.commit()
        positions = None
        if user is not None and (hint.status in ("TRADED", "CANCELLED", "REJECTED", "EXPIRED") or not hit):
            positions = await self.reconcile_positions(user)
        return {"matched": len(hit), "synced": synced, "positions_checked": positions is not None}

    # ------------------------------------------------------------ reconciliation
    async def reconcile_orders(self, limit: int = 100) -> dict:
        synced = recovered = errors = 0
        for o in self.db.scalars(select(Order).where(or_(Order.status.in_(ACTIVE), Order.protection.in_(prot.LIVE))).order_by(Order.created_at).limit(limit)):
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
