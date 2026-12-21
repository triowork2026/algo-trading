"""Risk engine. Independent of the strategy engine: it sees only an order intent and a context.
Fail-closed: unconfigured limits block new entries. Exits that reduce an existing long are allowed
even under the kill switch / loss limits (never trap the client in a position)."""
from dataclasses import dataclass, field
from datetime import datetime, time
from decimal import Decimal

from app.market_data.sessions import IST, MarketCalendar


@dataclass(frozen=True)
class RiskLimits:
    max_capital: Decimal = Decimal(0)
    max_order_value: Decimal = Decimal(0)
    max_daily_loss: Decimal = Decimal(0)
    max_open_positions: int = 0
    max_quantity: int = 0
    max_exposure: Decimal = Decimal(0)
    stale_price_seconds: int = 10
    session_start: str = "09:20"
    session_end: str = "15:15"
    allowed_instruments: tuple[str, ...] | None = None  # "NSE:SYMBOL"; None = no restriction
    kill_switch: bool = False
    duplicate_window_s: int = 30

    def unconfigured(self) -> list[str]:
        out = [n for n in ("max_capital", "max_order_value", "max_daily_loss", "max_open_positions",
                           "max_quantity", "max_exposure") if not getattr(self, n)]
        return out


@dataclass(frozen=True)
class OrderIntent:
    exchange: str
    symbol: str
    side: str  # BUY | SELL
    quantity: int
    price: Decimal  # reference price used for value checks
    idempotency_key: str
    source: str = "live"  # live | paper


@dataclass
class RiskContext:
    now: datetime
    calendar: MarketCalendar
    held_qty: int = 0                          # long quantity held in this instrument
    open_positions: int = 0                    # distinct instruments currently held
    capital_in_use: Decimal = Decimal(0)
    exposure: Decimal = Decimal(0)
    daily_pnl: Decimal = Decimal(0)            # realised + unrealised today (loss is negative)
    price_age_s: float | None = None           # None = unknown => treated as stale
    broker_healthy: bool = True
    seen_keys: set[str] = field(default_factory=set)
    recent_orders: list[tuple[str, str, int, datetime]] = field(default_factory=list)  # (key, side, qty, ts) per symbol


@dataclass(frozen=True)
class Violation:
    code: str
    msg: str


@dataclass
class RiskDecision:
    approved: bool
    violations: list[Violation]

    @property
    def codes(self) -> list[str]:
        return [v.code for v in self.violations]


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def validate(limits: RiskLimits, o: OrderIntent, ctx: RiskContext) -> RiskDecision:
    v: list[Violation] = []
    add = lambda c, m: v.append(Violation(c, m))  # noqa: E731
    value = o.price * o.quantity

    if o.side not in ("BUY", "SELL") or o.quantity <= 0 or o.price <= 0:
        add("INVALID_ORDER", "side must be BUY/SELL and quantity/price positive")
        return RiskDecision(False, v)

    if o.idempotency_key in ctx.seen_keys:
        add("DUPLICATE_ORDER", "idempotency key already used")
    now = ctx.now.astimezone(IST)
    for _, side, qty, ts in ctx.recent_orders:
        if side == o.side and qty == o.quantity and (now - ts.astimezone(IST)).total_seconds() < limits.duplicate_window_s:
            add("DUPLICATE_ORDER", f"identical order submitted within {limits.duplicate_window_s}s")
            break

    t = now.time()
    if not (ctx.calendar.is_trading_day(now.date()) and _t(limits.session_start) <= t < _t(limits.session_end)):
        add("OUTSIDE_SESSION", f"orders allowed only {limits.session_start}-{limits.session_end} IST on trading days")
    if o.source == "live" and not ctx.broker_healthy:
        add("BROKER_UNHEALTHY", "broker connection is not healthy")

    if o.side == "SELL":
        if o.quantity > ctx.held_qty:
            add("SHORT_SELL", f"cannot sell {o.quantity}; holding {ctx.held_qty} (cash equity, long-only)")
        return RiskDecision(not v, v)  # exit: entry limits intentionally not applied

    # ---- entries
    if limits.kill_switch:
        add("KILL_SWITCH", "kill switch is active: new entries are disabled")
    missing = limits.unconfigured()
    if missing:
        add("LIMITS_NOT_CONFIGURED", "set risk limits first: " + ", ".join(missing))
    if limits.allowed_instruments is not None and f"{o.exchange}:{o.symbol}" not in limits.allowed_instruments:
        add("INSTRUMENT_NOT_ALLOWED", f"{o.exchange}:{o.symbol} is not in the allowed list")
    if ctx.price_age_s is None or ctx.price_age_s > limits.stale_price_seconds:
        add("STALE_PRICE", "no fresh price for this instrument")
    if limits.max_quantity and o.quantity > limits.max_quantity:
        add("QTY_LIMIT", f"quantity {o.quantity} > max {limits.max_quantity}")
    if limits.max_order_value and value > limits.max_order_value:
        add("ORDER_VALUE_LIMIT", f"order value {value} > max {limits.max_order_value}")
    if limits.max_capital and ctx.capital_in_use + value > limits.max_capital:
        add("CAPITAL_LIMIT", f"capital in use {ctx.capital_in_use} + {value} > max {limits.max_capital}")
    if limits.max_exposure and ctx.exposure + value > limits.max_exposure:
        add("EXPOSURE_LIMIT", f"exposure {ctx.exposure} + {value} > max {limits.max_exposure}")
    if limits.max_open_positions and ctx.held_qty == 0 and ctx.open_positions >= limits.max_open_positions:
        add("MAX_POSITIONS", f"already {ctx.open_positions} open positions (max {limits.max_open_positions})")
    if limits.max_daily_loss and ctx.daily_pnl <= -limits.max_daily_loss:
        add("DAILY_LOSS", f"daily loss limit {limits.max_daily_loss} reached")
    return RiskDecision(not v, v)
