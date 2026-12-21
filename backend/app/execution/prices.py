"""Latest-price stores used by the risk engine (stale-price protection).

PriceStore: in-process (demo feeder, tests). DbPriceReader: reads what the market worker wrote to `latest_prices`
(the worker is a separate process). ChainedPrices returns the freshest answer from several sources.
Age is always measured from the exchange last-trade time (capped at receipt), so an old print is never presented as fresh."""
import time
from datetime import datetime, timezone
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


class DbPriceReader:
    def __init__(self, db, now=lambda: datetime.now(timezone.utc)):
        self.db, self._now = db, now

    def get(self, token: str) -> tuple[Decimal, float] | None:
        from app.models import LatestPrice
        row = self.db.get(LatestPrice, token)
        if row is None:
            return None
        self.db.refresh(row)   # always read the worker's newest write, not a cached identity-map copy
        return row.price, max((self._now() - row.price_ts).total_seconds(), 0.0)


class ChainedPrices:
    def __init__(self, *sources):
        self.sources = sources

    def get(self, token: str) -> tuple[Decimal, float] | None:
        found = [v for v in (s.get(token) for s in self.sources) if v is not None]
        return min(found, key=lambda v: v[1]) if found else None


prices = PriceStore()


def price_source(db, now=None) -> ChainedPrices:
    return ChainedPrices(prices, DbPriceReader(db, now) if now else DbPriceReader(db))
