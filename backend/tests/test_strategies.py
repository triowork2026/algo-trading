from datetime import datetime, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from app.brokers.base import RawCandle
from app.market_data.sessions import IST, MarketCalendar
from app.strategies import indicators as ind
from app.strategies.evaluator import MarketData, build_market_data, evaluate
from app.strategies.predefined import PREDEFINED, build
from app.strategies.schema import StrategyConfig, validation_errors

CAL = MarketCalendar()
SIZING = {"mode": "fixed_qty", "value": 10}


# ---- indicators vs known values
def test_ema_seed_and_recurrence():
    s = pd.Series([1, 2, 3, 4, 5, 6], dtype=float)
    e = ind.ema(s, 3)
    assert e.iloc[:2].isna().all() and e.iloc[2] == 2.0       # SMA seed
    assert e.iloc[3] == pytest.approx(0.5 * 4 + 0.5 * 2)      # alpha = 0.5


def test_rsi_wilder_reference():
    # classic Wilder example series (RSI-14 ~ 70.46 at index 14)
    c = [44.3389, 44.0902, 44.1497, 43.6124, 44.3278, 44.8264, 45.0955, 45.4245, 45.8433, 46.0826,
         45.8931, 46.0328, 45.6140, 46.2820, 46.2820]
    r = ind.rsi(pd.Series(c), 14)
    assert r.iloc[:14].isna().all() and r.iloc[14] == pytest.approx(70.46, abs=0.1)


def test_rsi_all_up_is_100_and_macd_warmup():
    assert ind.rsi(pd.Series(np.arange(1.0, 30)), 14).iloc[-1] == 100
    line, sig, hist = ind.macd(pd.Series(np.arange(1.0, 60)))
    assert line.iloc[:25].isna().all() and not np.isnan(line.iloc[25]) and sig.iloc[:33].isna().all()
    assert not np.isnan(sig.iloc[33])


# ---- schema validation
def cfg(**over):
    base = {"name": "t", "exchange": "NSE", "symbol": "DEMOA", "position_sizing": SIZING,
            "entry": {"op": "AND", "conditions": [{
                "left": {"type": "indicator", "name": "ema", "period": 9, "timeframe": "15m"}, "operator": ">",
                "right": {"type": "indicator", "name": "ema", "period": 21, "timeframe": "15m"}}]}}
    base.update(over)
    return base


def test_valid_and_timeframes():
    c = StrategyConfig.model_validate(cfg())
    assert c.timeframes == ["15m"]


@pytest.mark.parametrize("bad", [
    cfg(exchange="NYSE"), cfg(execution_mode="turbo"), cfg(entry=None), cfg(unknown=1),
    cfg(symbol="bad sym;"), cfg(stop_loss_pct=0), cfg(position_sizing={"mode": "capital_pct", "value": 150}),
    cfg(position_sizing={"mode": "fixed_qty", "value": 1.5}),
    cfg(entry={"op": "AND", "conditions": []}),
    cfg(entry={"op": "AND", "conditions": [{"left": {"type": "value", "value": 1}, "operator": ">",
                                             "right": {"type": "value", "value": 2}}]}),
    cfg(entry={"op": "AND", "conditions": [{"left": {"type": "indicator", "name": "ema", "timeframe": "5m"},
                                             "operator": ">", "right": {"type": "value", "value": 2}}]}),
    cfg(entry={"op": "AND", "conditions": [{"left": {"type": "indicator", "name": "rsi", "period": 14, "timeframe": "5m"},
                                             "operator": "crosses_above",
                                             "right": {"type": "indicator", "name": "ema", "period": 9, "timeframe": "1m"}}]}),
])
def test_invalid_configs_rejected(bad):
    assert validation_errors(bad)


# ---- evaluation: the spec's multi-timeframe example, no look-ahead
def raw_1m(closes, start):
    return [RawCandle(start + timedelta(minutes=i), Decimal(str(c)), Decimal(str(c + .1)), Decimal(str(c - .1)),
                      Decimal(str(c)), 100) for i, c in enumerate(closes)]


def spec_example() -> StrategyConfig:
    def i(name, tf, p=None):
        d = {"type": "indicator", "name": name, "timeframe": tf}
        if p: d["period"] = p
        return d
    return StrategyConfig.model_validate(cfg(entry={"op": "AND", "conditions": [
        {"left": i("ema", "15m", 9), "operator": ">", "right": i("ema", "15m", 21)},
        {"left": i("rsi", "5m", 14), "operator": ">", "right": {"type": "value", "value": 50}},
        {"left": i("close", "1m"), "operator": "crosses_above", "right": i("ema", "1m", 9)}]}))


def test_multi_timeframe_buy_and_explanation():
    # long steady uptrend over several sessions' worth of minutes in one day isn't possible (375/day),
    # so use one full day of 1m data rising, with a final dip then recovery above EMA9 on 1m.
    start = datetime(2026, 1, 5, 9, 15, tzinfo=IST)
    closes = list(np.linspace(100, 160, 340)) + [159.5, 159, 158.5, 158, 157.5, 162]
    candles = raw_1m(closes, start)
    as_of = start + timedelta(minutes=len(closes))
    c = spec_example()
    data = build_market_data(candles, c.timeframes, as_of, CAL)
    res = evaluate(c, data, in_position=False)
    assert res.action == "BUY", res.reasons
    assert set(res.candle_refs) == {"1m", "5m", "15m"} and len(res.reasons) == 3
    # look-ahead check: the 15m candle in progress at as_of must not be used
    last15 = datetime.fromisoformat(res.candle_refs["15m"])
    assert last15 + timedelta(minutes=15) <= as_of


def test_no_signal_when_insufficient_data():
    start = datetime(2026, 1, 5, 9, 15, tzinfo=IST)
    data = build_market_data(raw_1m([100] * 30, start), ["1m", "5m", "15m"], start + timedelta(minutes=30), CAL)
    res = evaluate(spec_example(), data, False)
    assert res.action is None and any("insufficient" in r for r in res.reasons)


def test_or_group_and_exit_only_when_in_position():
    c = StrategyConfig.model_validate(cfg(
        entry={"op": "OR", "conditions": [
            {"left": {"type": "indicator", "name": "close", "timeframe": "1m"}, "operator": ">", "right": {"type": "value", "value": 1e9}},
            {"left": {"type": "indicator", "name": "close", "timeframe": "1m"}, "operator": ">", "right": {"type": "value", "value": 0}}]},
        exit={"op": "AND", "conditions": [
            {"left": {"type": "indicator", "name": "close", "timeframe": "1m"}, "operator": ">", "right": {"type": "value", "value": 0}}]}))
    start = datetime(2026, 1, 5, 9, 15, tzinfo=IST)
    data = build_market_data(raw_1m([100, 101], start), ["1m"], start + timedelta(minutes=2), CAL)
    assert evaluate(c, data, False).action == "BUY"
    assert evaluate(c, data, True).action == "SELL"


def test_predefined_factories_validate_and_ema_cross_fires():
    for k in PREDEFINED:
        assert build(k, "NSE", "DEMOA", SIZING).kind == "predefined"
    c = build("ema_crossover", "NSE", "DEMOA", SIZING, {"fast": 3, "slow": 6, "timeframe": "1m"})
    start = datetime(2026, 1, 5, 9, 15, tzinfo=IST)
    closes = [100] * 10 + [99, 98, 97, 96, 97, 99, 103, 108]
    for n in range(12, len(closes) + 1):
        data = build_market_data(raw_1m(closes[:n], start), ["1m"], start + timedelta(minutes=n), CAL)
        if evaluate(c, data, False).action == "BUY":
            break
    else:
        pytest.fail("EMA crossover never fired")


# ---- signals: traceability + dedupe
def test_signal_record_dedupe(db):
    import uuid
    from sqlalchemy import text
    from app.models import Instrument, Strategy, StrategyVersion
    from app.strategies.evaluator import SignalResult
    from app.strategies.signals import record_signal
    s = Strategy(name="sig", kind="visual"); ins = Instrument(exchange="NSE", symbol="SIGX", broker_token="77")
    db.add_all([s, ins]); db.flush()
    v = StrategyVersion(strategy_id=s.id, version=1, config={}, config_hash="h"); db.add(v); db.commit()
    r = SignalResult("BUY", ["x"], {"1m": "2026-01-05T09:30:00+05:30"})
    assert record_signal(db, v.id, ins.id, r) is not None
    assert record_signal(db, v.id, ins.id, r) is None  # duplicate
    assert record_signal(db, v.id, ins.id, SignalResult(None, [], {})) is None
    row = db.execute(text("select reason, candle_refs from trade_signals")).one()
    assert row.candle_refs == {"1m": "2026-01-05T09:30:00+05:30"}
    db.execute(text("DELETE FROM trade_signals")); db.execute(text("ALTER TABLE strategy_versions DISABLE TRIGGER trg_strategy_versions_immutable"))
    db.execute(text("DELETE FROM strategy_versions")); db.execute(text("ALTER TABLE strategy_versions ENABLE TRIGGER trg_strategy_versions_immutable"))
    db.execute(text("DELETE FROM strategies")); db.execute(text("DELETE FROM instruments")); db.commit()
