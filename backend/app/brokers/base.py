"""Broker-independent adapter interface. Only code under app/brokers talks to a broker."""
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal


class BrokerError(Exception):
    """Broker rejected or failed the request (definitive failure)."""


class BrokerTimeout(BrokerError):
    """Outcome unknown. Caller MUST check the order book before any retry."""


class BrokerAuthError(BrokerError):
    pass


@dataclass(frozen=True)
class Profile:
    client_id: str
    name: str


@dataclass(frozen=True)
class Funds:
    available: Decimal
    used_margin: Decimal
    total: Decimal


@dataclass(frozen=True)
class InstrumentInfo:
    exchange: str
    symbol: str
    broker_token: str
    name: str = ""
    lot_size: int = 1
    tick_size: Decimal = Decimal("0.05")


@dataclass(frozen=True)
class RawCandle:
    ts: datetime  # candle open time, tz-aware
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int


@dataclass(frozen=True)
class Tick:
    broker_token: str
    ts: datetime  # exchange timestamp, tz-aware
    ltp: Decimal
    volume: int = 0  # quantity traded in THIS tick (adapters convert cumulative feeds to deltas)
    depth: dict | None = None


@dataclass(frozen=True)
class OrderRequest:
    broker_token: str
    exchange: str
    side: str  # BUY | SELL
    quantity: int
    order_type: str = "MARKET"  # MARKET | LIMIT
    price: Decimal | None = None
    product: str = "CNC"
    tag: str = ""  # our idempotency key, echoed by broker where supported


@dataclass
class OrderInfo:
    broker_order_id: str
    status: str  # OPEN | PARTIAL | FILLED | REJECTED | CANCELLED
    side: str
    quantity: int
    filled_quantity: int = 0
    avg_price: Decimal | None = None
    tag: str = ""
    broker_token: str = ""
    raw: dict = field(default_factory=dict)


@dataclass
class LegInfo:
    """One protective leg of a bracket (super) order."""
    name: str                   # TARGET_LEG | STOP_LOSS_LEG
    status: str                 # OPEN | PARTIAL | FILLED | CANCELLED | REJECTED | UNKNOWN
    quantity: int
    remaining: int
    price: Decimal | None = None          # limit price (target)
    trigger_price: Decimal | None = None  # stop trigger
    avg_price: Decimal | None = None      # actual fill price when the broker reports it

    @property
    def filled_quantity(self) -> int:
        return max(self.quantity - self.remaining, 0) if self.status in ("FILLED", "PARTIAL") else 0


@dataclass
class BracketInfo:
    entry: OrderInfo
    legs: list[LegInfo]


@dataclass(frozen=True)
class PositionInfo:
    broker_token: str
    quantity: int
    avg_price: Decimal


@dataclass(frozen=True)
class HoldingInfo:
    broker_token: str
    quantity: int
    avg_price: Decimal


class BrokerAdapter(ABC):
    name: str = "abstract"
    is_mock: bool = False

    @abstractmethod
    async def authenticate(self) -> None: ...
    @abstractmethod
    async def get_profile(self) -> Profile: ...
    @abstractmethod
    async def get_funds(self) -> Funds: ...
    @abstractmethod
    async def get_instruments(self) -> list[InstrumentInfo]: ...
    @abstractmethod
    async def get_historical_data(self, broker_token: str, timeframe: str,
                                  start: datetime, end: datetime) -> list[RawCandle]: ...
    @abstractmethod
    def connect_market_stream(self) -> AsyncIterator[Tick]: ...
    @abstractmethod
    async def subscribe_instruments(self, broker_tokens: list[str]) -> None: ...
    @abstractmethod
    async def unsubscribe_instruments(self, broker_tokens: list[str]) -> None: ...
    @abstractmethod
    async def place_order(self, req: OrderRequest) -> str:
        """Return broker order id. Acceptance is NOT a fill. May raise BrokerTimeout."""
    @abstractmethod
    async def modify_order(self, broker_order_id: str, quantity: int | None = None,
                           price: Decimal | None = None) -> None: ...
    @abstractmethod
    async def cancel_order(self, broker_order_id: str) -> None: ...
    @abstractmethod
    async def get_orders(self) -> list[OrderInfo]: ...
    @abstractmethod
    async def get_order_status(self, broker_order_id: str) -> OrderInfo: ...

    # --- bracket (entry + broker-resident stop-loss and target, one-cancels-other). Optional capability.
    supports_brackets = False

    async def place_bracket(self, req: "OrderRequest", stop_price: Decimal, target_price: Decimal,
                            trailing_jump: Decimal | None = None) -> str:
        raise BrokerError(f"{getattr(self, 'name', 'broker')} does not support bracket orders")

    async def get_bracket(self, broker_order_id: str) -> "BracketInfo":
        raise BrokerError(f"{getattr(self, 'name', 'broker')} does not support bracket orders")

    async def cancel_bracket_leg(self, broker_order_id: str, leg: str) -> None:
        raise BrokerError(f"{getattr(self, 'name', 'broker')} does not support bracket orders")

    def normalize_tag(self, tag: str) -> str:
        """Brokers may restrict tag length/charset; the same normalization is applied when placing and searching."""
        return tag

    async def find_order_by_tag(self, tag: str) -> OrderInfo | None:
        """Look for our idempotency tag in the broker order book. Used after a timeout, BEFORE any retry."""
        want = self.normalize_tag(tag)
        return next((o for o in await self.get_orders() if o.tag == want), None)
    @abstractmethod
    async def get_positions(self) -> list[PositionInfo]: ...
    @abstractmethod
    async def get_holdings(self) -> list[HoldingInfo]: ...
