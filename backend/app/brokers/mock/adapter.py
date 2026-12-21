"""Mock broker for development/tests. Fully in-memory: never touches the network.

All data is synthetic (seeded random walk). Everything it returns is DEMO data.
"""
import asyncio
import random
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from itertools import count

from app.brokers.base import (BracketInfo, BrokerAdapter, BrokerError, LegInfo, BrokerTimeout, Funds, HoldingInfo,
                              InstrumentInfo, OrderInfo, OrderRequest, PositionInfo, Profile,
                              RawCandle, Tick)

TF_MINUTES = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60}
_Q = Decimal("0.05")

DEMO_INSTRUMENTS = [
    InstrumentInfo("NSE", "DEMOA", "1001", "Demo Alpha Ltd"),
    InstrumentInfo("NSE", "DEMOB", "1002", "Demo Beta Ltd"),
    InstrumentInfo("BSE", "DEMOC", "2001", "Demo Gamma Ltd"),
]


def _px(x: float) -> Decimal:
    return (Decimal(str(round(x, 2))) / _Q).quantize(Decimal(1)) * _Q


class MockBroker(BrokerAdapter):
    name = "mock"
    is_mock = True
    supports_brackets = True

    def __init__(self, seed: int = 7, start_price: float = 100.0, cash: Decimal = Decimal("1000000")):
        self._rng = random.Random(seed)
        self._prices = {i.broker_token: start_price + n * 50 for n, i in enumerate(DEMO_INSTRUMENTS)}
        self._cash = cash
        self._subs: set[str] = set()
        self._orders: dict[str, OrderInfo] = {}
        self._positions: dict[str, tuple[int, Decimal]] = {}
        self._brackets: dict[str, dict] = {}
        self._ids = count(1)
        self._authed = False
        # test hooks: simulate a timeout where the broker DID or did NOT accept the order
        self.fail_next_place: str | None = None  # "timeout_accepted" | "timeout_lost" | "reject"
        self.stream_clock = datetime(2026, 1, 5, 9, 15, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        self.stream_interval = timedelta(seconds=1)
        self.stream_delay = 0.0

    def _need_auth(self) -> None:
        if not self._authed:
            raise BrokerError("not authenticated")

    async def authenticate(self) -> None:
        self._authed = True

    async def get_profile(self) -> Profile:
        self._need_auth()
        return Profile("MOCK-0001", "Mock Client (demo)")

    async def get_funds(self) -> Funds:
        self._need_auth()
        used = sum((q * p for q, p in self._positions.values()), Decimal(0))
        return Funds(self._cash, used, self._cash + used)

    async def get_instruments(self) -> list[InstrumentInfo]:
        self._need_auth()
        return list(DEMO_INSTRUMENTS)

    async def get_historical_data(self, broker_token, timeframe, start, end) -> list[RawCandle]:
        self._need_auth()
        if broker_token not in self._prices:
            raise BrokerError("unknown instrument")
        if timeframe not in TF_MINUTES:
            raise BrokerError("unsupported timeframe")
        rng = random.Random(f"{broker_token}{timeframe}{start.isoformat()}")
        step = timedelta(minutes=TF_MINUTES[timeframe])
        out, t, p = [], start, self._prices[broker_token]
        while t + step <= end:
            o = p
            c = o * (1 + rng.uniform(-0.003, 0.003))
            h, l = max(o, c) * 1.001, min(o, c) * 0.999
            out.append(RawCandle(t, _px(o), _px(h), _px(l), _px(c), rng.randint(1000, 50000)))
            p, t = c, t + step
        return out

    async def connect_market_stream(self) -> AsyncIterator[Tick]:  # type: ignore[override]
        self._need_auth()
        while True:
            await asyncio.sleep(self.stream_delay)  # always yield to the event loop
            for tok in sorted(self._subs):
                self._prices[tok] *= 1 + self._rng.uniform(-0.001, 0.001)
                yield Tick(tok, self.stream_clock, _px(self._prices[tok]), self._rng.randint(1, 100))
            self.stream_clock += self.stream_interval
            if not self._subs:
                await asyncio.sleep(0.01)

    async def subscribe_instruments(self, broker_tokens):
        self._subs.update(broker_tokens)

    async def unsubscribe_instruments(self, broker_tokens):
        self._subs.difference_update(broker_tokens)

    async def place_order(self, req: OrderRequest) -> str:
        self._need_auth()
        mode, self.fail_next_place = self.fail_next_place, None
        if mode == "reject":
            raise BrokerError("rejected by mock")
        if mode == "timeout_lost":
            raise BrokerTimeout("timeout; request never reached broker")
        if req.quantity <= 0 or req.broker_token not in self._prices:
            raise BrokerError("invalid order")
        oid = f"M{next(self._ids):06d}"
        px = _px(self._prices[req.broker_token])
        info = OrderInfo(oid, "OPEN", req.side, req.quantity, 0, None, req.tag, req.broker_token)
        if req.order_type == "MARKET" or (req.price is not None and (
                (req.side == "BUY" and req.price >= px) or (req.side == "SELL" and req.price <= px))):
            self._fill(info, px)
        self._orders[oid] = info
        if mode == "timeout_accepted":
            raise BrokerTimeout("timeout; broker accepted the order")
        return oid

    def set_price(self, broker_token: str, price: float | Decimal) -> None:
        """Test/demo hook: move the simulated market."""
        self._prices[broker_token] = float(price)

    async def place_bracket(self, req: OrderRequest, stop_price: Decimal, target_price: Decimal,
                            trailing_jump: Decimal | None = None) -> str:
        if not (0 < stop_price < target_price):
            raise BrokerError("invalid bracket prices")
        if trailing_jump is not None and trailing_jump <= 0:
            raise BrokerError("invalid trailing jump")
        oid = await self.place_order(req)  # honours the failure hooks; entry may fill immediately
        self._brackets[oid] = {"stop": stop_price, "target": target_price, "token": req.broker_token,
                               "jump": trailing_jump, "ref": self._orders[oid].avg_price or req.price,
                               "legs": {"TARGET_LEG": ["OPEN", 0, None], "STOP_LOSS_LEG": ["OPEN", 0, None]}}
        return oid

    def _eval_bracket(self, oid: str) -> None:
        b, entry = self._brackets[oid], self._orders[oid]
        legs = b["legs"]
        if entry.status != "FILLED" or not all(v[0] == "OPEN" for v in legs.values()):
            return
        px = _px(self._prices[b["token"]])
        hit = "STOP_LOSS_LEG" if px <= b["stop"] else "TARGET_LEG" if px >= b["target"] else None
        if hit is None:
            if b.get("jump") and b.get("ref"):   # stepped trailing (same rule as execution/trailing.py): new highs raise the stop
                from app.execution.trailing import advance
                b["stop"], b["ref"] = advance(b["stop"], b["ref"], px, b["jump"])
            return
        fill = px if hit == "STOP_LOSS_LEG" else b["target"]   # stop = market (may gap below trigger); target = limit
        exit_ = OrderInfo(f"M{next(self._ids):06d}", "OPEN", "SELL", entry.quantity, 0, None, "bracket-leg", b["token"])
        self._fill(exit_, fill)
        self._orders[exit_.broker_order_id] = exit_
        legs[hit] = ["FILLED", entry.quantity, fill]
        legs["TARGET_LEG" if hit == "STOP_LOSS_LEG" else "STOP_LOSS_LEG"][0] = "CANCELLED"   # one-cancels-other

    async def get_bracket(self, broker_order_id: str) -> BracketInfo:
        self._need_auth()
        if broker_order_id not in self._brackets:
            raise BrokerError("bracket order not found")
        self._eval_bracket(broker_order_id)
        b, entry = self._brackets[broker_order_id], self._orders[broker_order_id]
        out = []
        for name, (st, filled, avg) in b["legs"].items():
            out.append(LegInfo(name, st, entry.quantity, entry.quantity - filled, b["target"] if name == "TARGET_LEG" else None,
                               b["stop"] if name == "STOP_LOSS_LEG" else None, avg))
        return BracketInfo(entry, out)

    async def cancel_bracket_leg(self, broker_order_id: str, leg: str) -> None:
        self._need_auth()
        b = self._brackets.get(broker_order_id)
        if leg == "ENTRY_LEG":
            return await self.cancel_order(broker_order_id)
        if b is None or leg not in b["legs"]:
            raise BrokerError("bracket leg not found")
        self._eval_bracket(broker_order_id)
        if b["legs"][leg][0] != "OPEN":
            raise BrokerError(f"leg is {b['legs'][leg][0]}, not cancellable")
        b["legs"][leg][0] = "CANCELLED"

    def _fill(self, info: OrderInfo, px: Decimal) -> None:
        info.status, info.filled_quantity, info.avg_price = "FILLED", info.quantity, px
        sign = 1 if info.side == "BUY" else -1
        q, a = self._positions.get(info.broker_token, (0, Decimal(0)))
        nq = q + sign * info.quantity
        if nq == 0:
            self._positions.pop(info.broker_token, None)
        else:
            na = (a * q + px * info.quantity) / nq if sign * q >= 0 else a
            self._positions[info.broker_token] = (nq, na)
        self._cash -= sign * px * info.quantity

    async def modify_order(self, broker_order_id, quantity=None, price=None) -> None:
        o = await self.get_order_status(broker_order_id)
        if o.status != "OPEN":
            raise BrokerError("only open orders can be modified")
        if quantity:
            o.quantity = quantity

    async def cancel_order(self, broker_order_id) -> None:
        o = await self.get_order_status(broker_order_id)
        if o.status != "OPEN":
            raise BrokerError("only open orders can be cancelled")
        o.status = "CANCELLED"

    async def get_orders(self) -> list[OrderInfo]:
        self._need_auth()
        return list(self._orders.values())

    async def get_order_status(self, broker_order_id) -> OrderInfo:
        self._need_auth()
        try:
            return self._orders[broker_order_id]
        except KeyError:
            raise BrokerError("order not found") from None

    async def get_positions(self) -> list[PositionInfo]:
        self._need_auth()
        return [PositionInfo(t, q, a) for t, (q, a) in self._positions.items()]

    async def get_holdings(self) -> list[HoldingInfo]:
        self._need_auth()
        return []
