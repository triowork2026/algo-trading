"""Tick -> candle aggregation and historical resampling.

Rules: buckets are aligned to the 09:15 IST session open; a candle is *complete* only once
a later bucket starts or the bucket end has passed; only complete candles are emitted (so
strategies cannot see future/in-progress data); duplicates and late ticks are dropped;
gaps are never filled with fabricated candles.
"""
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal

from app.brokers.base import RawCandle, Tick
from app.market_data.sessions import IST, MarketCalendar

TF_MINUTES = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "1d": 375}
TIMEFRAMES = tuple(TF_MINUTES)


@dataclass(frozen=True)
class Candle:
    start: datetime  # IST-aware bucket open
    end: datetime    # bucket close (clipped to session close)
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    complete: bool = False


def bucket_bounds(ts: datetime, tf: str, cal: MarketCalendar) -> tuple[datetime, datetime]:
    ts = ts.astimezone(IST)
    s_open, s_close = cal.session_bounds(ts.date())
    if tf == "1d":
        return s_open, s_close
    step = timedelta(minutes=TF_MINUTES[tf])
    n = (ts - s_open) // step
    start = s_open + n * step
    return start, min(start + step, s_close)


def _merge(c: Candle, price: Decimal, vol: int) -> Candle:
    return replace(c, high=max(c.high, price), low=min(c.low, price), close=price, volume=c.volume + vol)


class CandleAggregator:
    def __init__(self, timeframes: tuple[str, ...], on_close: Callable[[str, str, Candle], None],
                 calendar: MarketCalendar):
        self.tfs, self.on_close, self.cal = timeframes, on_close, calendar
        self._cur: dict[tuple[str, str], Candle] = {}
        self._last_closed: dict[tuple[str, str], datetime] = {}
        self.dropped_late = 0
        self.dropped_off_session = 0

    def on_tick(self, tick: Tick) -> None:
        if not self.cal.is_open(tick.ts):
            self.dropped_off_session += 1
            return
        for tf in self.tfs:
            key = (tick.broker_token, tf)
            start, end = bucket_bounds(tick.ts, tf, self.cal)
            cur = self._cur.get(key)
            last = self._last_closed.get(key)
            late = start < cur.start if cur is not None else (last is not None and start <= last)
            if late:
                self.dropped_late += 1
                continue
            if cur is not None and start > cur.start:
                self._close(key, cur)
                cur = None
            if cur is None:
                self._cur[key] = Candle(start, end, tick.ltp, tick.ltp, tick.ltp, tick.ltp, tick.volume)
            else:
                self._cur[key] = _merge(cur, tick.ltp, tick.volume)

    def _close(self, key: tuple[str, str], c: Candle) -> None:
        if key in self._last_closed and c.start <= self._last_closed[key]:
            return  # duplicate guard
        self._last_closed[key] = c.start
        self._cur.pop(key, None)
        self.on_close(key[0], key[1], replace(c, complete=True))

    def flush(self, now: datetime) -> None:
        """Close buckets whose end has passed (call on a timer and at session close)."""
        for key, c in list(self._cur.items()):
            if c.end <= now.astimezone(IST):
                self._close(key, c)

    def in_progress(self, token: str, tf: str) -> Candle | None:
        """Incomplete candle for display only; never feed this to strategies."""
        return self._cur.get((token, tf))


def resample(candles: list[RawCandle], tf: str, as_of: datetime, cal: MarketCalendar) -> list[Candle]:
    """Aggregate lower-timeframe candles into `tf`. Only buckets that ended by `as_of` are returned
    (no look-ahead). Input must be 1m (or finer-than-tf) candles; duplicates by timestamp are ignored."""
    buckets: dict[datetime, list[RawCandle]] = {}
    ends: dict[datetime, datetime] = {}
    seen: set[datetime] = set()
    for c in sorted(candles, key=lambda x: x.ts):
        if c.ts in seen or not cal.is_open(c.ts):
            continue
        seen.add(c.ts)
        s, e = bucket_bounds(c.ts, tf, cal)
        buckets.setdefault(s, []).append(c)
        ends[s] = e
    as_of = as_of.astimezone(IST)
    out = []
    for s in sorted(buckets):
        if ends[s] > as_of:
            continue
        g = buckets[s]
        out.append(Candle(s, ends[s], g[0].open, max(x.high for x in g), min(x.low for x in g),
                          g[-1].close, sum(x.volume for x in g), True))
    return out
