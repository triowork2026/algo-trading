"""Market worker: Dhan live feed -> latest prices (Postgres) + completed candles + heartbeat.

Run: python -m app.workers.market_loop
Streams only what is needed: FEED_SYMBOLS, the risk allow-list and open positions (re-evaluated every 30 s).
With a mock broker there is no external feed; the worker idles (the demo price feeder lives inside the API in demo mode).
"""
import asyncio
import logging
import signal
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.brokers.base import Tick
from app.brokers.dhan import tokens
from app.brokers.dhan.feed import EXCHANGE_SEGMENT, DhanMarketFeed
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.session import get_db
from app.market_data.candles import Candle
from app.market_data.service import MarketDataService
from app.market_data.sessions import MarketCalendar
from app.market_data.store import save_candle
from app.models import Instrument, LatestPrice, Position, RiskSettings, WatchlistItem
from app.services import heartbeat

log = logging.getLogger("market_loop")
TIMEFRAMES = ("1m", "3m", "5m", "15m", "30m", "1h")
CONSUMER = "worker"


def wanted_instruments(db, settings: Settings) -> list[Instrument]:
    """Instruments to stream: FEED_SYMBOLS + every risk allow-list + open positions + active strategies + watchlists. Unknown symbols are skipped."""
    keys: set[str] = {x.strip().upper() for x in settings.feed_symbols.split(",") if x.strip()}
    for rs in db.scalars(select(RiskSettings)):
        keys |= {str(x).upper() for x in (rs.allowed_instruments or [])}
    by_key = {f"{i.exchange}:{i.symbol}": i for i in db.scalars(select(Instrument))}
    out = {k: by_key[k] for k in keys if k in by_key}
    for p in db.scalars(select(Position).where(Position.quantity != 0)):
        ins = db.get(Instrument, p.instrument_id)
        out[f"{ins.exchange}:{ins.symbol}"] = ins
    for w in db.scalars(select(WatchlistItem)):   # the Market Watch page
        ins = db.get(Instrument, w.instrument_id)
        out[f"{ins.exchange}:{ins.symbol}"] = ins
    from app.strategies.runner import load_specs   # active strategies stream their own instrument automatically
    for sp in load_specs(db):
        ins = db.get(Instrument, sp.instrument_id)
        out[f"{ins.exchange}:{ins.symbol}"] = ins
    return [v for _, v in sorted(out.items()) if v.exchange in EXCHANGE_SEGMENT]


class MarketWorker:
    def __init__(self, feed: DhanMarketFeed, db, settings: Settings | None = None, calendar: MarketCalendar | None = None):
        self.feed, self.db, self.settings = feed, db, settings or get_settings()
        self.cal = calendar or MarketCalendar()
        self.pending: dict[str, tuple] = {}          # token -> (price, price_ts), flushed once a second
        self.token_instrument: dict[str, Instrument] = {}
        self.candles_saved = 0
        self.service = MarketDataService(feed, self.cal, TIMEFRAMES, self._on_candle)
        raw = self.service.handle_tick

        def handle(tick: Tick) -> None:
            self.pending[tick.broker_token] = (tick.ltp, min(tick.ts, datetime.now(timezone.utc)))
            raw(tick)
        self.service.handle_tick = handle  # type: ignore[method-assign]

    def _on_candle(self, token: str, tf: str, c: Candle) -> None:
        ins = self.token_instrument.get(token)
        if ins is not None and save_candle(self.db, ins.id, tf, c):
            self.candles_saved += 1

    async def sync_subscriptions(self) -> None:
        self.db.expire_all()   # long-lived session: re-read the risk allow-list and positions
        want = wanted_instruments(self.db, self.settings)
        seg: dict[str, str] = {}
        for i in want:  # NSE sorts first; a token shared with BSE keeps the NSE segment (documented limitation)
            if i.broker_token in seg and seg[i.broker_token] != EXCHANGE_SEGMENT[i.exchange]:
                log.warning("token %s exists on both exchanges; streaming NSE only", i.broker_token)
                continue
            seg[i.broker_token] = EXCHANGE_SEGMENT[i.exchange]
            self.token_instrument[i.broker_token] = i
        self.feed.segments.update(seg)
        have = self.service.subs.tokens
        add, drop = sorted(set(seg) - have), sorted(have - set(seg))
        if add:
            await self.service.subs.subscribe(CONSUMER, add)
        if drop:
            await self.service.subs.unsubscribe(CONSUMER, drop)

    def flush_prices(self) -> int:
        if not self.pending:
            return 0
        batch, self.pending = self.pending, {}
        now = datetime.now(timezone.utc)
        for tok, (px, ts) in batch.items():
            stmt = insert(LatestPrice).values(broker_token=tok, price=px, price_ts=ts, received_at=now)
            self.db.execute(stmt.on_conflict_do_update(index_elements=["broker_token"], set_={
                "price": stmt.excluded.price, "price_ts": stmt.excluded.price_ts, "received_at": now}))
        self.db.commit()
        return len(batch)

    async def maintenance(self, stop: asyncio.Event) -> None:
        n = 0
        while not stop.is_set():
            try:
                if n % 30 == 0:
                    await self.sync_subscriptions()
                self.flush_prices()
                if n % 10 == 0:
                    st = self.feed.stats
                    heartbeat.beat(self.db, "market_loop", f"streaming {len(self.service.subs.tokens)} instruments; ticks={st['ticks']} "
                                   f"dropped_future={st['dropped_future']} reconnects={self.service.reconnects} candles={self.candles_saved}")
            except Exception:  # noqa: BLE001
                log.exception("market maintenance failed")
                self.db.rollback()
            n += 1
            try:
                await asyncio.wait_for(stop.wait(), 1.0)
            except asyncio.TimeoutError:
                pass


async def main() -> None:
    configure_logging()
    s = get_settings()
    db = next(get_db())
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    if not (s.dhan_feed_client_id and s.dhan_feed_access_token):
        log.warning("no DHAN_FEED_* credentials: market worker idle (no live feed). Orders will be blocked as STALE_PRICE.")
        while not stop.is_set():
            heartbeat.beat(db, "market_loop", "idle: no feed credentials configured")
            try:
                await asyncio.wait_for(stop.wait(), 30)
            except asyncio.TimeoutError:
                pass
        return
    def feed_credentials() -> tuple[str, str]:
        c = tokens.resolve("feed", get_settings())   # picks up a renewed token on every reconnect
        return c.client_id, c.token
    worker = MarketWorker(DhanMarketFeed(s.dhan_feed_client_id, s.dhan_feed_access_token, credentials=feed_credentials), db, s)
    runner = asyncio.create_task(worker.service.run())
    maint = asyncio.create_task(worker.maintenance(stop))
    await stop.wait()
    worker.service.stop()
    runner.cancel()
    await asyncio.gather(runner, maint, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
