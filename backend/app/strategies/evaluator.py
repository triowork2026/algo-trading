"""Evaluate a normalized config against COMPLETE candles only. Multi-timeframe aware, no look-ahead."""
import math
from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd

from app.market_data.candles import Candle, resample
from app.market_data.sessions import MarketCalendar
from app.strategies import indicators
from app.strategies.schema import Condition, ConditionGroup, IndicatorOperand, StrategyConfig, ValueOperand


@dataclass
class MarketData:
    """frames[tf] = DataFrame(open,high,low,close,volume) indexed by candle start; complete candles only."""
    frames: dict[str, pd.DataFrame]
    _cache: dict = field(default_factory=dict)

    def series(self, name: str, tf: str, period: int | None = None) -> pd.Series:
        key = (name, tf, period)
        if key not in self._cache:
            df = self.frames.get(tf)
            self._cache[key] = pd.Series(dtype=float) if df is None or df.empty else indicators.compute(name, df, period)
        return self._cache[key]

    def last_start(self, tf: str) -> datetime | None:
        df = self.frames.get(tf)
        return None if df is None or df.empty else df.index[-1].to_pydatetime()


def frames_from_candles(by_tf: dict[str, list[Candle]]) -> MarketData:
    frames = {}
    for tf, cs in by_tf.items():
        cs = [c for c in cs if c.complete]
        frames[tf] = pd.DataFrame(
            {k: [float(getattr(c, k)) for c in cs] for k in ("open", "high", "low", "close", "volume")},
            index=pd.DatetimeIndex([c.start for c in cs]))
    return MarketData(frames)


def build_market_data(candles_1m, tfs: list[str], as_of: datetime, cal: MarketCalendar) -> MarketData:
    """Resample 1m history to every needed timeframe, keeping only buckets finished by `as_of`."""
    return frames_from_candles({tf: resample(candles_1m, tf, as_of, cal) for tf in tfs})


def _label(o) -> str:
    if isinstance(o, ValueOperand):
        return f"{o.value:g}"
    p = f"{o.period}," if o.period else ""
    return f"{o.name.upper()}({p}{o.timeframe})"


def _vals(o, data: MarketData) -> tuple[float, float] | None:
    """(previous, current) of an operand on its own timeframe, or None if insufficient data."""
    if isinstance(o, ValueOperand):
        return o.value, o.value
    s = data.series(o.name, o.timeframe, o.period).dropna()
    if len(s) < 1:
        return None
    return (float(s.iloc[-2]) if len(s) > 1 else math.nan), float(s.iloc[-1])


def eval_condition(c: Condition, data: MarketData) -> tuple[bool, str]:
    l, r = _vals(c.left, data), _vals(c.right, data)
    text = f"{_label(c.left)} {c.operator.replace('_', ' ')} {_label(c.right)}"
    if l is None or r is None:
        return False, f"{text}: insufficient data"
    lp, lc = l
    rp, rc = r
    op = c.operator
    if op in ("crosses_above", "crosses_below"):
        if math.isnan(lp) or math.isnan(rp):
            return False, f"{text}: insufficient data"
        ok = (lp <= rp and lc > rc) if op == "crosses_above" else (lp >= rp and lc < rc)
    else:
        ok = {">": lc > rc, "<": lc < rc, ">=": lc >= rc, "<=": lc <= rc, "==": lc == rc}[op]
    return ok, f"{text} [{lc:.4g} vs {rc:.4g}] -> {'true' if ok else 'false'}"


def eval_group(g: ConditionGroup, data: MarketData) -> tuple[bool, list[str]]:
    results = [eval_condition(c, data) for c in g.conditions]
    flags = [r[0] for r in results]
    return (all(flags) if g.op == "AND" else any(flags)), [r[1] for r in results]


@dataclass
class SignalResult:
    action: str | None  # BUY | SELL | None
    reasons: list[str]
    candle_refs: dict[str, str]  # timeframe -> start of last complete candle used


def evaluate(cfg: StrategyConfig, data: MarketData, in_position: bool) -> SignalResult:
    refs = {tf: data.last_start(tf).isoformat() for tf in cfg.timeframes if data.last_start(tf)}
    group, action = (cfg.exit, "SELL") if in_position else (cfg.entry, "BUY")
    if group is None:
        return SignalResult(None, ["no exit rule configured"], refs)
    ok, reasons = eval_group(group, data)
    return SignalResult(action if ok else None, reasons, refs)
