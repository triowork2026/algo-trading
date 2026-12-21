import json
from decimal import Decimal as D

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.backtesting.engine import run_backtest
from app.brokers.base import BrokerError, OrderRequest
from app.execution import trailing
from app.execution.service import ExecutionBlocked
from app.market_data.sessions import MarketCalendar
from app.models import Order, Trade
from app.paper_trading.engine import PaperAccount
from app.strategies.schema import StrategyConfig
from tests.test_backtest import CAL, SIZING, ZERO, candles, close_gt, flat
from tests.test_execution import env, run, submit  # noqa: F401  (fixture + helpers)
from tests.test_protection import dhan


# ------------------------------------------------------------------ pure rule
def test_jump_is_pct_of_entry_rounded_down_to_tick_min_one_tick():
    assert trailing.jump_for(D(105), 2, D("0.05")) == D("2.10")
    assert trailing.jump_for(D(100), "1.5") == D("1.50")
    assert trailing.jump_for(D(10), "0.1", D("0.05")) == D("0.05")      # 0.01 -> never below one tick
    assert trailing.jump_for(D("333.33"), 1, D("0.05")) == D("3.30")


def test_advance_steps_in_whole_jumps_and_never_down():
    s, r, j = D(95), D(100), D(2)
    assert trailing.advance(s, r, D("101.9"), j) == (s, r)               # not a full jump yet
    assert trailing.advance(s, r, D("102"), j) == (D(97), D(102))        # exactly one jump
    assert trailing.advance(s, r, D("108.5"), j) == (D(103), D(108))     # four whole jumps at once (8.5 / 2)
    assert trailing.advance(D(103), D(108), D(90), j) == (D(103), D(108))   # a fall changes nothing
    assert trailing.advance(s, r, D(200), D(0)) == (s, r)               # no jump = no trailing


def test_schema_trailing_needs_stop_loss():
    base = {"name": "t", "exchange": "NSE", "symbol": "DEMOA", "position_sizing": SIZING,
            "entry": {"op": "AND", "conditions": [{"left": {"type": "indicator", "name": "close", "timeframe": "1m"}, "operator": ">",
                                                    "right": {"type": "value", "value": 1}}]}}
    with pytest.raises(ValidationError, match="needs stop_loss_pct"):
        StrategyConfig.model_validate({**base, "trailing_stop_pct": 1})
    assert StrategyConfig.model_validate({**base, "stop_loss_pct": 5, "trailing_stop_pct": 1}).trailing_stop_pct == 1
    with pytest.raises(ValidationError):
        StrategyConfig.model_validate({**base, "stop_loss_pct": 5, "trailing_stop_pct": 0})


# ------------------------------------------------------------------ backtest
RUN_THEN_FALL = flat(99, 2) + [(99, 103, 98, 102), (105, 106, 104, 105),            # signal on bar 2, entry at bar 3 open = 105
                               (105, 112, 105, 111),                              # runs up
                               (111, 111, 100, 101)]                              # falls back through the trailed stop


def test_backtest_trailing_stop_locks_in_profit_that_a_fixed_stop_would_give_back():
    fixed = run_backtest(close_gt(100, stop_loss_pct=5, position_sizing=SIZING), candles(RUN_THEN_FALL), CAL, D(100000), ZERO)
    trail = run_backtest(close_gt(100, stop_loss_pct=5, trailing_stop_pct=2, position_sizing=SIZING), candles(RUN_THEN_FALL), CAL, D(100000), ZERO)
    t = trail.trades[0]
    # entry 105, stop0 99.75, jump 2.10; bar 4 high 112 -> 3 jumps -> stop 106.05; bar 5 low 100 hits it, filled at the stop
    assert t.exit_reason == "trailing_stop" and t.exit_price == D("106.05") and t.pnl > 0
    assert fixed.trades[0].exit_reason == "end_of_data"                          # the fixed stop (99.75) was never touched
    assert fixed.trades[0].exit_price == D(101) and fixed.trades[0].pnl < t.pnl


def test_backtest_trailing_has_no_lookahead_inside_a_bar():
    # one bar spikes to 120 and crashes to 100 in the same candle: the stop still sits at 99.75 during that candle
    data = flat(99, 2) + [(99, 103, 98, 102), (105, 106, 104, 105), (105, 120, 100.5, 101)]
    r = run_backtest(close_gt(100, stop_loss_pct=5, trailing_stop_pct=2, position_sizing=SIZING), candles(data), CAL, D(100000), ZERO)
    assert r.trades[0].exit_reason == "end_of_data"                              # not stopped out by the same bar's own high


def test_backtest_without_trailing_is_unchanged():
    r = run_backtest(close_gt(100, stop_loss_pct=5, position_sizing=SIZING), candles(RUN_THEN_FALL), CAL, D(100000), ZERO)
    assert all(t.exit_reason != "trailing_stop" for t in r.trades)


# ------------------------------------------------------------------ paper trading
def test_paper_position_trails_and_exits_as_trailing_stop(db):
    from datetime import datetime, timezone
    now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)
    acc = PaperAccount(D(100000), ZERO)
    key = ("NSE", "DEMOA")
    p = acc.buy(key, 10, D(100), now, stop_pct=5, target_pct=50, trail_pct=2)
    assert p.stop == D(95) and p.trail_jump == D("2.00")
    assert acc.on_price(key, D("103"), now) is None and p.stop == D(97)          # one jump (high 103 >= 102)
    assert acc.on_price(key, D("109"), now) is None and p.stop == D(103)         # (109-102)/2 = 3 more jumps
    ct = acc.on_price(key, D("100.5"), now)                                       # falls through the raised stop
    assert ct.reason == "trailing_stop" and ct.pnl > 0 and key not in acc.positions


def test_paper_fixed_stop_reason_unchanged_and_no_trail_without_pct():
    from datetime import datetime, timezone
    now = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)
    acc = PaperAccount(D(100000), ZERO); key = ("NSE", "DEMOA")
    p = acc.buy(key, 10, D(100), now, stop_pct=5, target_pct=50)
    assert p.trail_jump is None
    acc.on_price(key, D(120), now)
    assert p.stop == D(95)
    assert acc.on_price(key, D(94), now).reason == "stop_loss"


# ------------------------------------------------------------------ live (broker-resident) on the simulator
def trailing_bracket(svc, ins, user, key="t1", jump="2"):
    return submit(svc, ins, user, key=key, qty=10, stop_price=D("95"), target_price=D("130"), trail_jump=D(jump))


def test_broker_trails_the_stop_and_the_raised_stop_fires(env, db):
    svc, ins, user, rs, store = env
    o = trailing_bracket(svc, ins, user)
    assert o.protection == "active" and o.trail_jump == D("2.0000") and o.stop_price == D("95.0000")
    svc.broker.set_price("1001", 109)                                # 4 jumps above the 100 entry -> stop 103
    run(svc.sync_order(o))
    assert D(o.legs["STOP_LOSS_LEG"]["trigger"]) == D("103.0000") and o.protection == "active"
    from app.api.v1.trading import _current_stop
    assert _current_stop(o) == "103.0000" and o.stop_price == D("95.0000")     # the placed stop is kept; the live one is shown
    svc.broker.set_price("1001", 102)                                # falls through 103 (above the ORIGINAL 95 stop)
    run(svc.sync_order(o))
    assert o.protection == "stop_hit"
    sell = db.scalar(select(Trade).where(Trade.side == "SELL"))
    assert sell.price == D("102.0000") and sell.realized_pnl > 0              # exited in profit because the stop had trailed


def test_fixed_bracket_does_not_trail(env, db):
    svc, ins, user, *_ = env
    o = submit(svc, ins, user, key="f1", qty=10, stop_price=D("95"), target_price=D("130"))
    svc.broker.set_price("1001", 109)
    run(svc.sync_order(o))
    assert D(o.legs["STOP_LOSS_LEG"]["trigger"]) == D("95.0000") and o.trail_jump is None


@pytest.mark.parametrize("jump", ["0", "-1", "30"])
def test_bad_trailing_jump_is_blocked_before_the_broker(env, db, jump):
    svc, ins, user, *_ = env
    with pytest.raises(ExecutionBlocked) as e:
        trailing_bracket(svc, ins, user, key=f"bad{jump}", jump=jump)       # 30 >= target - entry (30)
    assert e.value.codes == ["BAD_PROTECTION"] and run(svc.broker.get_orders()) == []


def test_trailing_without_a_bracket_is_blocked(env, db):
    svc, ins, user, *_ = env
    with pytest.raises(ExecutionBlocked) as e:
        submit(svc, ins, user, key="nb", qty=5, trail_jump=D(1))
    assert e.value.codes == ["BAD_PROTECTION"] and run(svc.broker.get_orders()) == []
    p = svc.preview(user, run(svc.ensure_account(user)), env_ins(svc), "BUY", 5, None, "pv", "manual", None, None, D(1))
    assert not p["can_submit"] and any("trailing" in x for x in p["protection_problems"])


def env_ins(svc):
    return svc.db.scalar(select(__import__("app.models", fromlist=["Instrument"]).Instrument))


def test_exit_cancels_a_trailing_bracket_like_any_other(env, db):
    svc, ins, user, *_ = env
    o = trailing_bracket(svc, ins, user)
    sell = submit(svc, ins, user, side="SELL", key="x1")
    assert sell.status == "FILLED" and o.protection == "cancelled"


# ------------------------------------------------------------------ Dhan request
def test_dhan_sends_trailing_jump_and_zero_when_absent():
    seen = []

    def h(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"orderId": "112", "orderStatus": "PENDING"})
    b = dhan(h)
    req = OrderRequest("14366", "NSE", "BUY", 10, "LIMIT", D("13.00"), tag="b1")
    run(b.place_bracket(req, D("12.50"), D("14.00"), D("0.10")))
    run(b.place_bracket(req, D("12.50"), D("14.00")))
    assert seen[0]["trailingJump"] == 0.1 and seen[1]["trailingJump"] == 0
    for bad in (D(0), D(-1), D(5)):                                      # not positive / larger than the stop-to-target range
        with pytest.raises(BrokerError):
            run(b.place_bracket(req, D("12.50"), D("14.00"), bad))
    assert len(seen) == 2
