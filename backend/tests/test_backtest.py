from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from app.backtesting.costs import CostConfig, order_cost, slipped
from app.backtesting.engine import run_backtest
from app.brokers.base import RawCandle
from app.market_data.sessions import IST, MarketCalendar
from app.strategies.evaluator import build_market_data, evaluate
from app.strategies.schema import StrategyConfig
from tests.test_strategies import SIZING, cfg

CAL = MarketCalendar()
START = datetime(2026, 1, 5, 9, 15, tzinfo=IST)
ZERO = CostConfig(stt_pct_sell=D(0), exchange_pct=D(0), sebi_pct=D(0), stamp_pct_buy=D(0), gst_pct=D(0), slippage_bps=D(0))


def candles(ohlc):
    return [RawCandle(START + timedelta(minutes=i), D(str(o)), D(str(h)), D(str(l)), D(str(c)), 100)
            for i, (o, h, l, c) in enumerate(ohlc)]


def flat(p, n):
    return [(p, p + .5, p - .5, p)] * n


def close_gt(level, **over):  # entry: close(1m) > level ; exit: close(1m) < level2 if given
    c = {"entry": {"op": "AND", "conditions": [{"left": {"type": "indicator", "name": "close", "timeframe": "1m"},
                                                "operator": ">", "right": {"type": "value", "value": level}}]}}
    c.update(over)
    return StrategyConfig.model_validate(cfg(**c))


def test_costs_math():
    c = CostConfig(brokerage_flat=D(20), brokerage_cap=D(20), stt_pct_sell=D("0.1"), exchange_pct=D("0.003"),
                   sebi_pct=D("0.0001"), stamp_pct_buy=D("0.015"), gst_pct=D(18))
    buy, sell = order_cost(c, "BUY", 100, D(100)), order_cost(c, "SELL", 100, D(100))
    base = D(20) + D(10000) * D("0.003") / 100 + D(10000) * D("0.0001") / 100
    assert buy == pytest.approx(base * D("1.18") + D(10000) * D("0.015") / 100)
    assert sell == pytest.approx(base * D("1.18") + D(10000) * D("0.1") / 100)
    assert slipped(CostConfig(slippage_bps=D(10)), "BUY", D(100)) == D("100.1")
    assert slipped(CostConfig(slippage_bps=D(10)), "SELL", D(100)) == D("99.9")


def test_fills_at_next_open_not_signal_bar():
    # bar 2 closes above 100 (signal) -> must fill at bar 3's OPEN (105), not bar 2's close (102)
    data = candles(flat(99, 2) + [(99, 103, 98, 102), (105, 106, 104, 105)] + flat(105, 3))
    r = run_backtest(close_gt(100, position_sizing=SIZING), data, CAL, D(100000), ZERO)
    t = r.trades[0]
    assert t.entry_price == D("105") and t.entry_ts == START + timedelta(minutes=3)


def test_stop_loss_and_costs_and_pnl():
    data = candles(flat(99, 2) + [(99, 103, 98, 102), (105, 106, 104, 105), (105, 105, 100, 101)] + flat(101, 3))
    c = close_gt(100, stop_loss_pct=2, position_sizing={"mode": "fixed_qty", "value": 10})
    r = run_backtest(c, data, CAL, D(100000), ZERO)
    t = r.trades[0]
    assert t.exit_reason == "stop_loss" and t.exit_price == D("105") * D("0.98")  # 102.9
    assert t.pnl == (D("102.9") - 105) * 10
    r2 = run_backtest(c, data, CAL, D(100000), CostConfig(slippage_bps=D(5)))
    assert r2.trades[0].costs > 0 and r2.trades[0].pnl < t.pnl


def test_gap_through_stop_fills_at_open_and_stop_wins_tie():
    data = candles(flat(99, 2) + [(99, 103, 98, 102), (105, 106, 104, 105), (90, 91, 89, 90)] + flat(90, 2))
    r = run_backtest(close_gt(100, stop_loss_pct=2, position_sizing=SIZING), data, CAL, D(100000), ZERO)
    assert r.trades[0].exit_price == D("90")  # gap: open, not the stop price
    both = candles(flat(99, 2) + [(99, 103, 98, 102), (105, 106, 104, 105), (105, 120, 90, 100)] + flat(100, 2))
    r = run_backtest(close_gt(100, stop_loss_pct=2, target_pct=5, position_sizing=SIZING), both, CAL, D(100000), ZERO)
    assert r.trades[0].exit_reason == "stop_loss"


def test_target_and_exit_signal_and_end_of_data():
    up = candles(flat(99, 2) + [(99, 103, 98, 102), (105, 106, 104, 105), (105, 112, 105, 111)] + flat(111, 2))
    r = run_backtest(close_gt(100, target_pct=5, position_sizing=SIZING), up, CAL, D(100000), ZERO)
    assert r.trades[0].exit_reason == "target" and r.trades[0].exit_price == D("105") * D("1.05")
    # exit rule: close < 100 -> SELL at next open
    ex = {"op": "AND", "conditions": [{"left": {"type": "indicator", "name": "close", "timeframe": "1m"}, "operator": "<",
                                       "right": {"type": "value", "value": 100}}]}
    d2 = candles(flat(99, 2) + [(99, 103, 98, 102), (105, 106, 104, 105), (104, 104, 98, 98), (97, 98, 96, 97), (97, 97, 97, 97)])
    r = run_backtest(close_gt(100, exit=ex, position_sizing=SIZING), d2, CAL, D(100000), ZERO)
    assert r.trades[0].exit_reason == "signal" and r.trades[0].exit_price == D("97")
    r = run_backtest(close_gt(100, position_sizing=SIZING), candles(flat(99, 2) + [(99, 103, 98, 102), (105, 106, 104, 105), (105, 106, 104, 106)]), CAL, D(100000), ZERO)
    assert r.trades[0].exit_reason == "end_of_data" and r.warnings


def test_metrics_and_equity_curve():
    # two trades: one win, one loss
    ex = {"op": "AND", "conditions": [{"left": {"type": "indicator", "name": "close", "timeframe": "1m"}, "operator": "<",
                                       "right": {"type": "value", "value": 100}}]}
    seq = flat(99, 2) + [(99, 103, 98, 102), (110, 111, 109, 110), (95, 96, 94, 95), (95, 96, 94, 95),
                         (99, 103, 98, 102), (102, 103, 101, 102), (90, 91, 89, 90), (90, 91, 89, 90)]
    r = run_backtest(close_gt(100, exit=ex, position_sizing=SIZING), candles(seq), CAL, D(100000), ZERO)
    m = r.metrics
    assert m["total_trades"] == 2 and m["winning_trades"] + m["losing_trades"] == 2
    assert D(m["net_pnl"]) == D(m["gross_profit"]) - D(m["gross_loss"])
    assert D(m["final_equity"]) == D(100000) + D(m["net_pnl"])
    assert len(r.equity_curve) == len(seq) and m["max_drawdown"] != "0"
    assert "Historical simulation" in m["disclaimer"]


def test_cursor_matches_prefix_computation_no_lookahead():
    """Signals from the cursor view at step t must equal signals computed from candles up to t only."""
    import numpy as np
    closes = list(np.linspace(100, 120, 120)) + list(np.linspace(120, 105, 60)) + list(np.linspace(105, 125, 90))
    raw = candles([(c, c + .2, c - .2, c) for c in closes])
    ema = {"op": "AND", "conditions": [{"left": {"type": "indicator", "name": "ema", "period": 5, "timeframe": "5m"},
                                        "operator": "crosses_above", "right": {"type": "indicator", "name": "ema", "period": 12, "timeframe": "5m"}}]}
    c = StrategyConfig.model_validate(cfg(entry=ema, position_sizing=SIZING))
    r = run_backtest(c, raw, CAL, D(100000), ZERO)
    # independently recompute BUY signal bars with prefix-only data
    prefix_signal_bars = []
    for n in range(2, len(raw)):
        md = build_market_data(raw[:n], ["5m"], raw[n - 1].ts + timedelta(minutes=1), CAL)
        if evaluate(c, md, False).action == "BUY":
            prefix_signal_bars.append(raw[n].ts)  # fills at open of the next bar
    entries = [t.entry_ts for t in r.trades]
    assert entries and entries[0] == prefix_signal_bars[0]


def test_sizing_capital_pct_and_insufficient_cash():
    data = candles(flat(99, 2) + [(99, 103, 98, 102), (100, 101, 99, 100)] + flat(100, 2))
    c = close_gt(100, position_sizing={"mode": "capital_pct", "value": 50})
    r = run_backtest(c, data, CAL, D(10000), ZERO)
    assert r.trades[0].qty == 50  # 50% of 10000 / price 100
    r = run_backtest(close_gt(100, position_sizing={"mode": "fixed_qty", "value": 1000}), data, CAL, D(10000), ZERO)
    assert r.trades == [] and any("insufficient" in w for w in r.warnings)


def test_python_strategy_rejected():
    c = StrategyConfig.model_validate(cfg(kind="python", entry=None, python_timeframes=["5m"]))
    with pytest.raises(ValueError):
        run_backtest(c, candles(flat(100, 5)), CAL, D(1000))
