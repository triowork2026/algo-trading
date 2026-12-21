"""Event-driven backtester (long-only cash equity).

Realism rules:
- A signal uses only candles COMPLETE at that moment; the order fills at the NEXT 1m candle's open (never the same bar).
- Fills include adverse slippage and full transaction costs.
- Stop-loss / target are checked on later candles using high/low; if both are touched in one candle the stop is assumed
  to hit first (conservative); gaps through a level fill at the open.
- Indicators are causal, so they are computed once on the whole series and *truncated by a cursor* to what was known at
  each step (tested equal to computing on the prefix only).
- Open positions at the end are closed at the last close ("end_of_data") and flagged.
This is a historical SIMULATION. It is not evidence of future or live performance."""
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal as D

import pandas as pd

from app.brokers.base import RawCandle
from app.backtesting.costs import CostConfig, order_cost, slipped
from app.execution import trailing
from app.market_data.candles import resample
from app.market_data.sessions import IST, MarketCalendar
from app.strategies.evaluator import MarketData, evaluate
from app.strategies.schema import StrategyConfig


class CursorMarketData(MarketData):
    """Full-series indicators, exposed only up to the candles complete at `now`."""

    def __init__(self, frames: dict[str, pd.DataFrame], ends: dict[str, list[datetime]]):
        super().__init__(frames)
        self._ends = ends
        self._k: dict[str, int] = {tf: 0 for tf in frames}
        self._full: dict = {}

    def advance(self, now: datetime) -> None:
        for tf, e in self._ends.items():
            self._k[tf] = bisect_right(e, now)

    def series(self, name, tf, period=None):
        key = (name, tf, period)
        if key not in self._full:
            self._full[key] = super().series(name, tf, period) if tf in self.frames else pd.Series(dtype=float)
        return self._full[key].iloc[: self._k.get(tf, 0)]

    def last_start(self, tf):
        k = self._k.get(tf, 0)
        return None if k == 0 else self.frames[tf].index[k - 1].to_pydatetime()


@dataclass
class Trade:
    entry_ts: datetime
    exit_ts: datetime
    qty: int
    entry_price: D
    exit_price: D
    costs: D
    pnl: D  # net of costs
    exit_reason: str  # signal | stop_loss | trailing_stop | target | end_of_data


@dataclass
class BacktestResult:
    trades: list[Trade]
    equity_curve: list[tuple[datetime, D]]
    metrics: dict
    warnings: list[str] = field(default_factory=list)


def run_backtest(cfg: StrategyConfig, candles_1m: list[RawCandle], cal: MarketCalendar, initial_capital: D,
                 costs: CostConfig = CostConfig()) -> BacktestResult:
    if cfg.kind == "python":
        raise ValueError("Python strategies cannot be backtested yet (sandbox start-up cost per bar)")
    cs = sorted({c.ts: c for c in candles_1m if cal.is_open(c.ts)}.values(), key=lambda c: c.ts)
    warnings: list[str] = []
    if len(cs) < 2:
        raise ValueError("not enough candles")
    horizon = cs[-1].ts + pd.Timedelta(minutes=1)
    frames, ends = {}, {}
    for tf in cfg.timeframes:
        rc = resample(cs, tf, horizon, cal)
        frames[tf] = pd.DataFrame({k: [float(getattr(c, k)) for c in rc] for k in ("open", "high", "low", "close", "volume")},
                                  index=pd.DatetimeIndex([c.start for c in rc]))
        ends[tf] = [c.end for c in rc]
    md = CursorMarketData(frames, ends)

    cash = initial_capital
    pos = None  # dict(qty, entry_price(fill), entry_ts, entry_cost, stop, target)
    trades: list[Trade] = []
    curve: list[tuple[datetime, D]] = []
    pending: str | None = None  # BUY | SELL to execute at next open

    def stop_reason(p) -> str:
        return "trailing_stop" if p.get("jump") and p["stop0"] is not None and p["stop"] > p["stop0"] else "stop_loss"

    def close(ts, raw_price, reason):
        nonlocal cash, pos
        px = slipped(costs, "SELL", raw_price)
        cost = order_cost(costs, "SELL", pos["qty"], px)
        cash += px * pos["qty"] - cost
        pnl = (px - pos["entry_price"]) * pos["qty"] - pos["entry_cost"] - cost
        trades.append(Trade(pos["entry_ts"], ts, pos["qty"], pos["entry_price"], px, pos["entry_cost"] + cost, pnl, reason))
        pos = None

    for i, c in enumerate(cs):
        o, h, l, cl = (D(str(x)) for x in (c.open, c.high, c.low, c.close))
        # 1) execute order decided on the PREVIOUS candle at this candle's open
        if pending == "BUY" and pos is None:
            px = slipped(costs, "BUY", o)
            sz = cfg.position_sizing
            qty = int(sz.value) if sz.mode == "fixed_qty" else int((cash * D(str(sz.value)) / 100) / px)
            cost = order_cost(costs, "BUY", qty, px) if qty > 0 else D(0)
            if qty > 0 and px * qty + cost <= cash:
                cash -= px * qty + cost
                pos = dict(qty=qty, entry_price=px, entry_ts=c.ts, entry_cost=cost,
                           stop=px * (1 - D(str(cfg.stop_loss_pct)) / 100) if cfg.stop_loss_pct else None,
                           target=px * (1 + D(str(cfg.target_pct)) / 100) if cfg.target_pct else None,
                           jump=trailing.jump_for(px, cfg.trailing_stop_pct) if cfg.trailing_stop_pct else None, ref=px, stop0=None)
                pos["stop0"] = pos["stop"]
            else:
                warnings.append(f"{c.ts.isoformat()}: BUY skipped (insufficient cash or zero quantity)")
        elif pending == "SELL" and pos is not None:
            close(c.ts, o, "signal")
        pending = None
        # 2) stop / target on this candle (not on the entry candle's pre-entry range: entry at open, so full range applies)
        if pos is not None:
            if pos["stop"] is not None and o <= pos["stop"]:
                close(c.ts, o, stop_reason(pos))
            elif pos["stop"] is not None and l <= pos["stop"]:
                close(c.ts, pos["stop"], stop_reason(pos))
            elif pos["target"] is not None and o >= pos["target"]:
                close(c.ts, o, "target")
            elif pos["target"] is not None and h >= pos["target"]:
                close(c.ts, pos["target"], "target")
        # 2b) trailing: raise the stop from this candle's high; it applies from the NEXT candle (no look-ahead inside a bar)
        if pos is not None and pos.get("jump") and pos["stop"] is not None:
            pos["stop"], pos["ref"] = trailing.advance(pos["stop"], pos["ref"], h, pos["jump"])
        # 3) mark to market at close
        curve.append((c.ts, cash + (cl * pos["qty"] if pos else D(0))))
        # 4) decide using only candles complete at this candle's END; executes next candle
        md.advance(c.ts + pd.Timedelta(minutes=1))
        if i < len(cs) - 1:
            res = evaluate(cfg, md, in_position=pos is not None)
            pending = res.action
    if pos is not None:
        close(cs[-1].ts, D(str(cs[-1].close)), "end_of_data")
        curve[-1] = (curve[-1][0], cash)
        warnings.append("open position closed at last close (end_of_data)")
    return BacktestResult(trades, curve, metrics(trades, curve, initial_capital, costs), warnings)


def metrics(trades: list[Trade], curve, capital: D, costs: CostConfig) -> dict:
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    gp, gl = sum((t.pnl for t in wins), D(0)), -sum((t.pnl for t in losses), D(0))
    peak, mdd = capital, D(0)
    for _, eq in curve:
        peak = max(peak, eq)
        mdd = max(mdd, peak - eq)
    n = len(trades)
    return {
        "total_trades": n, "winning_trades": len(wins), "losing_trades": len(losses),
        "win_rate_pct": float(D(len(wins)) / n * 100) if n else 0.0,
        "gross_profit": str(gp), "gross_loss": str(gl), "net_pnl": str(sum((t.pnl for t in trades), D(0))),
        "total_costs": str(sum((t.costs for t in trades), D(0))),
        "max_drawdown": str(mdd), "max_drawdown_pct": float(mdd / peak * 100) if peak else 0.0,
        "profit_factor": float(gp / gl) if gl > 0 else None,
        "avg_profit": str(gp / len(wins)) if wins else "0", "avg_loss": str(gl / len(losses)) if losses else "0",
        "initial_capital": str(capital), "final_equity": str(curve[-1][1]) if curve else str(capital),
        "disclaimer": "Historical simulation. Not real trading; not indicative of future results.",
    }


def downsample(curve, max_points: int = 500):
    if len(curve) <= max_points:
        return curve
    step = len(curve) / max_points
    return [curve[int(i * step)] for i in range(max_points - 1)] + [curve[-1]]
