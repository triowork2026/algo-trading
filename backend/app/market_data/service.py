import asyncio
import logging
from collections.abc import Callable
from decimal import Decimal

from app.brokers.base import BrokerAdapter, BrokerAuthError, Tick
from app.market_data.candles import Candle, CandleAggregator
from app.market_data.feed_monitor import FeedMonitor
from app.market_data.sessions import MarketCalendar
from app.market_data.subscriptions import SubscriptionManager

log = logging.getLogger(__name__)


class MarketDataService:
    """broker stream -> feed monitor -> candle aggregator. Reconnects with capped backoff."""

    def __init__(self, broker: BrokerAdapter, calendar: MarketCalendar, timeframes: tuple[str, ...],
                 on_candle: Callable[[str, str, Candle], None], monitor: FeedMonitor | None = None):
        self.broker = broker
        self.monitor = monitor or FeedMonitor(calendar)
        self.subs = SubscriptionManager(broker)
        self.agg = CandleAggregator(timeframes, on_candle, calendar)
        self.ltp: dict[str, Decimal] = {}
        self.reconnects = 0
        self._stop = asyncio.Event()

    def handle_tick(self, tick: Tick) -> None:
        self.monitor.record_tick(tick.broker_token)
        self.ltp[tick.broker_token] = tick.ltp
        self.agg.on_tick(tick)

    async def run(self, max_backoff: float = 30.0, base_backoff: float = 1.0) -> None:
        backoff = base_backoff
        while not self._stop.is_set():
            try:
                await self.broker.authenticate()
                await self.subs.resubscribe_all()
                self.monitor.connected = True
                async for tick in self.broker.connect_market_stream():
                    backoff = base_backoff
                    self.handle_tick(tick)
                    if self._stop.is_set():
                        break
            except asyncio.CancelledError:
                raise
            except BrokerAuthError as e:
                # bad/expired token or missing Data API plan: hammering the server risks a block, so wait long
                log.error("market stream authentication problem: %s", str(e)[:200])
                backoff = max(backoff, 120.0)
            except Exception:  # noqa: BLE001 - any stream failure triggers reconnect
                log.exception("market stream failed")
            self.monitor.connected = False
            if self._stop.is_set():
                break
            self.reconnects += 1
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, max_backoff)

    def stop(self) -> None:
        self._stop.set()
