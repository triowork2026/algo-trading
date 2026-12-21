"""Strategy worker: completed candles (written by the market worker) -> StrategyRunner -> paper / manual / auto.

Run: python -m app.workers.strategy_loop
- Candles come from `market_candles`; prices from `latest_prices`. No broker feed access in this process.
- paper  : simulated fills through the same risk engine.   manual: signal stored for approval in Live Trading.
- auto   : handed to ExecutionService (compliance gate + risk engine + idempotent submit). Python strategies are not run here.
- Candles older than SIGNAL_MAX_AGE_S are used only to warm indicators, never to trade (no catch-up trading after downtime).
"""
import asyncio
import logging
import signal
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.brokers.base import BrokerError
from app.brokers.registry import get_broker
from app.core.config import Settings, get_settings
from app.execution import trailing
from app.core.logging import configure_logging
from app.database.session import get_db
from app.execution.auto import AutoExecutor
from app.execution.prices import price_source
from app.execution.service import ExecutionService
from app.backtesting.costs import CostConfig
from app.market_data.candles import TF_MINUTES, Candle, bucket_bounds
from app.market_data.sessions import IST, MarketCalendar
from app.models import MarketCandle, PaperTrade, Position, Strategy, User
from app.paper_trading.engine import PaperAccount, PaperPosition, PaperTrader
from app.services import heartbeat, risk_service
from app.strategies.runner import MAX_HISTORY, Spec, StrategyRunner, load_specs

log = logging.getLogger("strategy_loop")


def to_candle(row: MarketCandle, cal: MarketCalendar) -> Candle:
    start = row.ts.astimezone(IST)
    _, end = bucket_bounds(start, row.timeframe, cal)
    return Candle(start, end, row.open, row.high, row.low, row.close, row.volume, True)


class StrategyWorker:
    def __init__(self, db: Session, user: User, settings: Settings | None = None, calendar: MarketCalendar | None = None,
                 now=lambda: datetime.now(timezone.utc), broker_factory=None):
        self.db, self.user, self.settings = db, user, settings or get_settings()
        self.cal, self.now = calendar or MarketCalendar(), now
        self.broker_factory = broker_factory or (lambda: get_broker(self.settings.broker))
        rs = risk_service.get_settings(db, user)
        self.trader = PaperTrader(PaperAccount(rs.max_capital, CostConfig()),
                                  lambda: risk_service.to_limits(risk_service.get_settings(self.db, self.user)), self.cal)
        self.runner = StrategyRunner(db, self.trader, [], on_auto=self._queue_auto, held_fn=self._held)
        self.cursor: dict[tuple[str, str], datetime] = {}
        self.auto_queue: list[tuple] = []
        self.restored = False
        self.stats = {"candles": 0, "catchup_skipped": 0, "auto_sent": 0}

    # ------------------------------------------------------------ specs and history
    def _held(self, spec: Spec) -> bool:
        q = self.db.scalar(select(func.coalesce(func.sum(Position.quantity), 0)).where(Position.instrument_id == spec.instrument_id))
        return int(q or 0) > 0

    def _queue_auto(self, spec, res, sid, key) -> None:
        self.auto_queue.append((sid, key))

    def refresh_specs(self) -> None:
        """Re-read active strategies (activation, pause, new versions) and warm history for newly needed streams."""
        self.db.expire_all()
        specs = load_specs(self.db)
        self.runner.specs = specs
        for sp in specs:
            for tf in sp.cfg.timeframes:
                if (sp.broker_token, tf) not in self.cursor:
                    self._warm(sp, tf)
        if not self.restored:
            self._restore_paper(specs)
            self.restored = True

    def _warm(self, spec: Spec, tf: str) -> None:
        rows = list(self.db.scalars(select(MarketCandle).where(MarketCandle.instrument_id == spec.instrument_id, MarketCandle.timeframe == tf)
                                    .order_by(MarketCandle.ts.desc()).limit(MAX_HISTORY)))[::-1]
        candles = [to_candle(r, self.cal) for r in rows]
        self.runner.seed_history(spec.broker_token, tf, candles)
        self.cursor[(spec.broker_token, tf)] = rows[-1].ts if rows else datetime.min.replace(tzinfo=timezone.utc)

    def _restore_paper(self, specs: list[Spec]) -> None:
        """Rebuild open simulated positions after a restart (cash is derived; stop/target re-derived from the strategy)."""
        by_version = {s.version_id: s for s in specs}
        acc = self.trader.account
        opened = D(0)
        for t in self.db.scalars(select(PaperTrade).where(PaperTrade.status == "open")):
            sp = by_version.get(t.strategy_version_id)
            if sp is None:
                continue
            stop = t.entry_price * (1 - D(str(sp.cfg.stop_loss_pct)) / 100) if sp.cfg.stop_loss_pct else None
            target = t.entry_price * (1 + D(str(sp.cfg.target_pct)) / 100) if sp.cfg.target_pct else None
            jump = trailing.jump_for(t.entry_price, sp.cfg.trailing_stop_pct) if (stop and sp.cfg.trailing_stop_pct) else None
            # trailing progress is not persisted: after a restart the stop is re-derived and re-trails from the next prices
            acc.positions[(sp.cfg.exchange, sp.cfg.symbol)] = PaperPosition(t.id, t.quantity, t.entry_price, t.opened_at, D(0), stop, target, t.entry_price,
                                                                              jump, t.entry_price if jump else None, stop)
            opened += t.entry_price * t.quantity
        realized = self.db.scalar(select(func.coalesce(func.sum(PaperTrade.pnl), 0)).where(PaperTrade.status == "closed")) or D(0)
        acc.cash = acc.initial_cash + D(realized) - opened

    # ------------------------------------------------------------ candles
    async def poll_candles(self) -> int:
        n = 0
        stale = timedelta(seconds=self.settings.signal_max_age_s)
        tokens = {sp.broker_token: sp for sp in self.runner.specs}
        for (token, tf), cur in sorted(self.cursor.items()):
            sp = tokens.get(token)
            if sp is None:
                continue
            rows = self.db.scalars(select(MarketCandle).where(MarketCandle.instrument_id == sp.instrument_id, MarketCandle.timeframe == tf,
                                                                MarketCandle.ts > cur).order_by(MarketCandle.ts).limit(500))
            for r in rows:
                c = to_candle(r, self.cal)
                self.cursor[(token, tf)] = r.ts
                if self.now() - c.end > stale:
                    self.runner.seed_history(token, tf, [c])   # warm only; never trade on an old candle
                    self.stats["catchup_skipped"] += 1
                    continue
                px = price_source(self.db, self.now).get(token)
                self.runner.on_candle(token, tf, c, px[1] if px else None)
                self.stats["candles"] += 1
                n += 1
                await self.drain_auto()
        return n

    async def drain_auto(self) -> None:
        if not self.auto_queue:
            return
        queue, self.auto_queue = self.auto_queue, []
        broker = self.broker_factory()
        try:
            svc = ExecutionService(self.db, broker, settings=self.settings, price_store=price_source(self.db, self.now), clock=self.now)
            auto = AutoExecutor(self.db, svc, self.user)
            for sid, key in queue:
                await auto.handle(sid, key)
                self.stats["auto_sent"] += 1
        except BrokerError as e:   # e.g. identity check failed: leave the signals as recorded, do not retry blindly
            log.error("auto execution unavailable: %s", str(e)[:200])
        finally:
            close = getattr(broker, "aclose", None)
            if close:
                await close()

    # ------------------------------------------------------------ prices (paper stop-loss / target)
    def poll_prices(self) -> None:
        src, limit = price_source(self.db, self.now), risk_service.get_settings(self.db, self.user).stale_price_seconds
        now = self.now()
        for sp in self.runner.specs:
            if sp.mode != "paper":
                continue
            v = src.get(sp.broker_token)
            if v is not None and v[1] <= max(limit, 1):
                self.runner.on_tick(sp.broker_token, v[0], now)

    async def cycle(self, n: int) -> None:
        self.db.expire_all()   # the session lives for days: never trust cached rows (risk limits, kill switch, strategy state)
        if n % 5 == 0:
            self.refresh_specs()
        await self.poll_candles()
        self.poll_prices()
        if n % 5 == 0:
            heartbeat.beat(self.db, "strategy_loop", f"running {len(self.runner.specs)} strategies; candles={self.stats['candles']} "
                           f"catchup_skipped={self.stats['catchup_skipped']} auto_sent={self.stats['auto_sent']}")


async def main(interval_s: float = 2.0) -> None:
    configure_logging()
    db = next(get_db())
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    user = None
    while not stop.is_set() and user is None:
        user = db.scalars(select(User).order_by(User.created_at)).first()
        if user is None:
            heartbeat.beat(db, "strategy_loop", "idle: no user exists yet")
            await asyncio.sleep(10)
    if user is None:
        return
    w = StrategyWorker(db, user)
    n = 0
    while not stop.is_set():
        try:
            await w.cycle(n)
        except Exception:  # noqa: BLE001 - the loop must survive anything
            log.exception("strategy cycle failed")
            db.rollback()
        n += 1
        try:
            await asyncio.wait_for(stop.wait(), interval_s)
        except asyncio.TimeoutError:
            pass


if __name__ == "__main__":
    asyncio.run(main())
