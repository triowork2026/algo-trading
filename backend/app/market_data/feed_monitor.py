"""Stale-feed detection. A connected WebSocket does not mean data is valid."""
from collections.abc import Callable
from datetime import datetime, timezone

from app.market_data.sessions import MarketCalendar


class FeedMonitor:
    def __init__(self, calendar: MarketCalendar, max_tick_age_s: float = 10.0,
                 max_heartbeat_age_s: float = 30.0, clock: Callable[[], datetime] | None = None):
        self.cal, self.max_tick, self.max_hb = calendar, max_tick_age_s, max_heartbeat_age_s
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._last_tick: dict[str, datetime] = {}
        self._last_any: datetime | None = None
        self._last_hb: datetime | None = None
        self.connected = False

    def record_tick(self, token: str) -> None:
        now = self.clock()
        self._last_tick[token] = self._last_any = now

    def record_heartbeat(self) -> None:
        self._last_hb = self.clock()

    def tick_age(self, token: str) -> float | None:
        t = self._last_tick.get(token)
        return None if t is None else (self.clock() - t).total_seconds()

    def is_stale(self, token: str) -> bool:
        """True if no recent tick for token. Used by the risk engine (stale-price protection)."""
        age = self.tick_age(token)
        return age is None or age > self.max_tick

    def status(self) -> dict:
        now = self.clock()
        market_open = self.cal.is_open(now)
        any_age = None if self._last_any is None else (now - self._last_any).total_seconds()
        hb_age = None if self._last_hb is None else (now - self._last_hb).total_seconds()
        stale = market_open and self.connected and (any_age is None or any_age > self.max_tick)
        hb_lost = self.connected and (self._last_hb is not None and hb_age > self.max_hb)
        healthy = self.connected and market_open and not stale and not hb_lost
        return {"connected": self.connected, "market_open": market_open, "stale": bool(stale),
                "heartbeat_lost": bool(hb_lost), "last_tick_age_s": any_age, "healthy": healthy}
