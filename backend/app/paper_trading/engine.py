"""Paper trading: simulated fills on live prices. NEVER imports or calls a broker adapter."""
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal as D

from app.backtesting.costs import CostConfig, order_cost, slipped
from app.execution import trailing
from app.market_data.sessions import IST, MarketCalendar
from app.risk.engine import OrderIntent, RiskContext, RiskDecision, RiskLimits, validate
from app.strategies.evaluator import SignalResult
from app.strategies.schema import StrategyConfig

Key = tuple[str, str]  # (exchange, symbol)


@dataclass
class PaperPosition:
    trade_id: uuid.UUID
    qty: int
    avg_price: D
    entry_ts: datetime
    entry_cost: D
    stop: D | None
    target: D | None
    last_price: D
    trail_jump: D | None = None   # stepped trailing stop (see execution/trailing.py)
    trail_ref: D | None = None
    stop0: D | None = None        # the initial stop: a stop above it was raised by trailing


@dataclass
class ClosedTrade:
    trade_id: uuid.UUID
    key: Key
    qty: int
    entry_price: D
    exit_price: D
    pnl: D  # net of costs
    costs: D
    reason: str  # signal | stop_loss | trailing_stop | target
    entry_ts: datetime
    exit_ts: datetime


class PaperAccount:
    def __init__(self, cash: D, costs: CostConfig = CostConfig()):
        self.initial_cash, self.cash, self.costs = cash, cash, costs
        self.positions: dict[Key, PaperPosition] = {}
        self.closed: list[ClosedTrade] = []

    def buy(self, key: Key, qty: int, ltp: D, ts: datetime, stop_pct=None, target_pct=None, trail_pct=None) -> PaperPosition:
        px = slipped(self.costs, "BUY", ltp)
        cost = order_cost(self.costs, "BUY", qty, px)
        if px * qty + cost > self.cash:
            raise ValueError("insufficient paper cash")
        self.cash -= px * qty + cost
        p = self.positions.get(key)
        if p:  # average in
            tot = p.qty + qty
            p.avg_price, p.qty, p.entry_cost = (p.avg_price * p.qty + px * qty) / tot, tot, p.entry_cost + cost
        else:
            p = PaperPosition(uuid.uuid4(), qty, px, ts, cost, None, None, ltp)
            self.positions[key] = p
        if stop_pct:
            p.stop = p.avg_price * (1 - D(str(stop_pct)) / 100)
        if target_pct:
            p.target = p.avg_price * (1 + D(str(target_pct)) / 100)
        if stop_pct:
            p.stop0 = p.stop
        if stop_pct and trail_pct:
            p.trail_jump, p.trail_ref = trailing.jump_for(p.avg_price, trail_pct), p.avg_price
        return p

    def sell(self, key: Key, qty: int, ltp: D, ts: datetime, reason: str, at_exact: bool = False) -> ClosedTrade:
        p = self.positions[key]
        if qty > p.qty:
            raise ValueError("cannot sell more than held")
        px = ltp if at_exact else slipped(self.costs, "SELL", ltp)
        cost = order_cost(self.costs, "SELL", qty, px)
        entry_cost = p.entry_cost * qty / p.qty
        pnl = (px - p.avg_price) * qty - entry_cost - cost
        self.cash += px * qty - cost
        ct = ClosedTrade(p.trade_id, key, qty, p.avg_price, px, pnl, entry_cost + cost, reason, p.entry_ts, ts)
        self.closed.append(ct)
        if qty == p.qty:
            del self.positions[key]
        else:
            p.qty -= qty
            p.entry_cost -= entry_cost
        return ct

    def on_price(self, key: Key, price: D, ts: datetime) -> ClosedTrade | None:
        """Mark price; trigger stop-loss/target. Gaps fill at the observed price, never at a better level."""
        p = self.positions.get(key)
        if not p:
            return None
        p.last_price = price
        if p.stop is not None and price <= p.stop:
            trailed = p.trail_jump is not None and p.stop0 is not None and p.stop > p.stop0
            return self.sell(key, p.qty, price, ts, "trailing_stop" if trailed else "stop_loss")
        if p.target is not None and price >= p.target:
            return self.sell(key, p.qty, price, ts, "target")
        if p.trail_jump is not None and p.stop is not None:   # checked after the exits: a new high raises the stop for later ticks
            p.stop, p.trail_ref = trailing.advance(p.stop, p.trail_ref, price, p.trail_jump)
        return None

    def unrealized(self) -> D:
        return sum(((p.last_price - p.avg_price) * p.qty for p in self.positions.values()), D(0))

    def realized_on(self, day) -> D:
        return sum((t.pnl for t in self.closed if t.exit_ts.astimezone(IST).date() == day), D(0))

    def equity(self) -> D:
        return self.cash + sum((p.last_price * p.qty for p in self.positions.values()), D(0))


@dataclass
class Outcome:
    status: str  # filled | rejected | ignored
    decision: RiskDecision | None = None
    position: PaperPosition | None = None
    closed: ClosedTrade | None = None
    detail: str = ""


class PaperTrader:
    """Signal -> RISK ENGINE -> simulated fill. Same risk path as live orders (source='paper')."""

    def __init__(self, account: PaperAccount, limits_provider, calendar: MarketCalendar):
        self.account, self.limits_provider, self.cal = account, limits_provider, calendar
        self.seen_keys: set[str] = set()
        self.recent: dict[Key, list] = {}

    def _context(self, key: Key, now: datetime, price_age_s) -> RiskContext:
        a = self.account
        p = a.positions.get(key)
        return RiskContext(
            now=now, calendar=self.cal, held_qty=p.qty if p else 0, open_positions=len(a.positions),
            capital_in_use=sum((x.avg_price * x.qty for x in a.positions.values()), D(0)),
            exposure=sum((x.last_price * x.qty for x in a.positions.values()), D(0)),
            daily_pnl=a.realized_on(now.astimezone(IST).date()) + a.unrealized(),
            price_age_s=price_age_s, broker_healthy=True, seen_keys=self.seen_keys, recent_orders=self.recent.get(key, []))

    def quantity(self, cfg: StrategyConfig, ltp: D) -> int:
        sz = cfg.position_sizing
        return int(sz.value) if sz.mode == "fixed_qty" else int(self.account.equity() * D(str(sz.value)) / 100 / ltp)

    def handle_signal(self, cfg: StrategyConfig, res: SignalResult, ltp: D, price_age_s: float | None,
                      now: datetime, idempotency_key: str) -> Outcome:
        if res.action is None:
            return Outcome("ignored", detail="no action")
        key = (cfg.exchange, cfg.symbol)
        held = self.account.positions.get(key)
        qty = held.qty if (res.action == "SELL" and held) else self.quantity(cfg, ltp)
        intent = OrderIntent(cfg.exchange, cfg.symbol, res.action, qty, ltp, idempotency_key, source="paper")
        decision = validate(self.limits_provider(), intent, self._context(key, now, price_age_s))
        if not decision.approved:
            return Outcome("rejected", decision, detail="; ".join(v.msg for v in decision.violations))
        self.seen_keys.add(idempotency_key)
        self.recent.setdefault(key, []).append((idempotency_key, res.action, qty, now))
        try:
            if res.action == "BUY":
                pos = self.account.buy(key, qty, ltp, now, cfg.stop_loss_pct, cfg.target_pct, cfg.trailing_stop_pct)
                return Outcome("filled", decision, position=pos)
            return Outcome("filled", decision, closed=self.account.sell(key, qty, ltp, now, "signal"))
        except ValueError as e:
            return Outcome("rejected", decision, detail=str(e))
