"""Strategy runner: complete candle -> evaluate active strategies -> record signal -> (paper) risk + simulated fill.
Manual-mode signals are stored for client approval (live execution arrives in Phase 5). No broker access here."""
import logging
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from decimal import Decimal as D

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.market_data.candles import Candle
from app.models import Instrument, Strategy, StrategyVersion
from app.paper_trading import store as paper_store
from app.paper_trading.engine import PaperTrader
from app.strategies.evaluator import evaluate, frames_from_candles
from app.strategies.schema import StrategyConfig
from app.strategies.signals import dedupe_key, record_signal

log = logging.getLogger(__name__)
MAX_HISTORY = 600


@dataclass
class Spec:
    strategy_id: uuid.UUID
    version_id: uuid.UUID
    instrument_id: uuid.UUID
    broker_token: str
    cfg: StrategyConfig
    mode: str


def load_specs(db: Session) -> list[Spec]:
    out = []
    q = select(Strategy).where(Strategy.is_active.is_(True), Strategy.paused.is_(False), Strategy.kind != "python")
    for s in db.scalars(q):
        v = db.get(StrategyVersion, s.current_version_id)
        cfg = StrategyConfig.model_validate(v.config)
        ins = db.scalar(select(Instrument).where(Instrument.exchange == cfg.exchange, Instrument.symbol == cfg.symbol))
        if ins:
            out.append(Spec(s.id, v.id, ins.id, ins.broker_token, cfg, s.execution_mode))
    return out


class StrategyRunner:
    def __init__(self, db: Session, trader: PaperTrader, specs: list[Spec], on_auto=None, held_fn=None):
        """on_auto(spec, result, signal_id, dedupe_key): hands an auto-mode signal to the execution engine.
        held_fn(spec) -> bool: whether a live position is held (auto/manual modes)."""
        self.db, self.trader, self.specs = db, trader, specs
        self.on_auto, self.held_fn = on_auto, held_fn
        self.history: dict[tuple[str, str], deque] = defaultdict(lambda: deque(maxlen=MAX_HISTORY))
        self.last_ltp: dict[str, D] = {}
        self.outcomes: list = []

    def seed_history(self, token: str, tf: str, candles: list[Candle]) -> None:
        self.history[(token, tf)].extend(c for c in candles if c.complete)

    def on_candle(self, token: str, tf: str, c: Candle, price_age_s: float | None = 0.0) -> None:
        if not c.complete:
            return
        h = self.history[(token, tf)]
        if h and h[-1].start >= c.start:
            return  # duplicate / out-of-order
        h.append(c)
        for spec in self.specs:
            if spec.broker_token != token or tf not in spec.cfg.timeframes:
                continue
            try:
                self._run(spec, c, price_age_s)
            except Exception:  # noqa: BLE001 - one bad strategy must not stop the others
                log.exception("strategy %s failed", spec.strategy_id)

    def on_tick(self, token: str, price: D, ts) -> None:
        """Keep marks fresh and trigger paper stop-loss / target."""
        self.last_ltp[token] = price
        for spec in self.specs:
            if spec.broker_token == token and spec.mode == "paper":
                ct = self.trader.account.on_price((spec.cfg.exchange, spec.cfg.symbol), price, ts)
                if ct:
                    paper_store.save_close(self.db, ct.trade_id, ct.exit_price, ct.pnl, ts)

    def _run(self, spec: Spec, c: Candle, price_age_s) -> None:
        key = (spec.cfg.exchange, spec.cfg.symbol)
        data = frames_from_candles({tf: list(self.history[(spec.broker_token, tf)]) for tf in spec.cfg.timeframes})
        in_pos = key in self.trader.account.positions if spec.mode == "paper" else bool(self.held_fn and self.held_fn(spec))
        res = evaluate(spec.cfg, data, in_pos)
        sid = record_signal(self.db, spec.version_id, spec.instrument_id, res)
        if sid is None:
            return  # nothing to do, or duplicate signal for this trigger candle
        if spec.mode == "auto":
            if self.on_auto:
                self.on_auto(spec, res, sid, dedupe_key(spec.version_id, spec.instrument_id, res.action, res.candle_refs))
            return
        if spec.mode != "paper":
            return  # manual: stays 'new' until the client approves it in Live Trading
        ltp = self.last_ltp.get(spec.broker_token, c.close)
        out = self.trader.handle_signal(spec.cfg, res, ltp, price_age_s, c.end,
                                        dedupe_key(spec.version_id, spec.instrument_id, res.action, res.candle_refs))
        self.outcomes.append(out)
        if out.status == "filled":
            if out.position and res.action == "BUY":
                paper_store.save_open(self.db, out.position.trade_id, spec.version_id, spec.instrument_id,
                                      out.position.qty, out.position.avg_price, c.end)
            if out.closed:
                paper_store.save_close(self.db, out.closed.trade_id, out.closed.exit_price, out.closed.pnl, c.end)
