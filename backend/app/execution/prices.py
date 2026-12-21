"""Latest-price store used by the risk engine (stale-price protection). In-process; the market worker/feeder updates it.
(When the market feed runs in a separate process this must move to Redis; the interface stays the same.)"""
import time
from decimal import Decimal


class PriceStore:
    def __init__(self, clock=time.monotonic):
        self._p: dict[str, tuple[Decimal, float]] = {}
        self._clock = clock

    def set(self, token: str, price: Decimal) -> None:
        self._p[token] = (price, self._clock())

    def get(self, token: str) -> tuple[Decimal, float] | None:
        """(price, age_seconds) or None if never seen."""
        v = self._p.get(token)
        return None if v is None else (v[0], self._clock() - v[1])


prices = PriceStore()
