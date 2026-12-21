import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest
from sqlalchemy import select, func

from app.core.config import Settings
from app.market_data.sessions import IST
from app.models import (Instrument, LatestPrice, MarketCandle, Order, PaperTrade, Position, RiskSettings, Strategy,
                        StrategyVersion, TradeSignal)
from app.workers.strategy_loop import StrategyWorker
from tests.test_backtest import close_gt

START = datetime(2026, 1, 5, 10, 0, tzinfo=IST)


def run(c):
    return asyncio.run(c)


def candle(db, ins, i, px, tf="1m"):
    st = START + timedelta(minutes=i)
    db.add(MarketCandle(instrument_id=ins.id, timeframe=tf, ts=st.astimezone(timezone.utc), open=D(px), high=D(px), low=D(px), close=D(px), volume=1))
    db.commit()
    return st + timedelta(minutes=1)         # candle end


@pytest.fixture
def env(db, user):
    import app.brokers.registry as reg
    reg._MOCK = None
    ins = Instrument(exchange="NSE", symbol="DEMOA", broker_token="1001")
    db.add(ins)
    db.add(RiskSettings(user_id=user.id, max_capital=D(1000000), max_order_value=D(100000), max_daily_loss=D(50000), max_open_positions=5,
                        max_quantity=1000, max_exposure=D(1000000), compliance={}))
    db.commit()

    def make(mode="paper", **over):
        s = Strategy(name=f"s-{mode}", kind="visual", execution_mode=mode, is_active=True)
        db.add(s); db.flush()
        cfgm = close_gt(100, execution_mode=mode, position_sizing={"mode": "fixed_qty", "value": 5}, **over)
        v = StrategyVersion(strategy_id=s.id, version=1, config=cfgm.model_dump(mode="json"), config_hash="h")
        db.add(v); db.flush(); s.current_version_id = v.id; db.commit()
        return s, v

    def worker(now):
        w = StrategyWorker(db, user, Settings(_env_file=None), now=lambda: now)
        return w

    def price(px, at):
        db.merge(LatestPrice(broker_token="1001", price=D(px), price_ts=at, received_at=at)); db.commit()
    yield ins, make, worker, price
    reg._MOCK = None


def test_paper_strategy_trades_on_new_complete_candle_and_never_touches_orders(db, env):
    ins, make, worker, price = env
    make("paper")
    candle(db, ins, 0, 99)                                   # history before the worker starts
    end = candle(db, ins, 1, 102)
    now = end + timedelta(seconds=5)
    price(102, now.astimezone(timezone.utc))
    w = worker(now)
    w.refresh_specs()
    assert w.cursor[("1001", "1m")] is not None and len(w.runner.specs) == 1
    # warm-up consumed both candles as history WITHOUT trading
    assert db.scalar(select(func.count()).select_from(PaperTrade)) == 0
    end2 = candle(db, ins, 2, 103)
    w.now = lambda: end2 + timedelta(seconds=5)
    price(103, w.now().astimezone(timezone.utc))
    assert run(w.poll_candles()) == 1
    t = db.scalar(select(PaperTrade))
    assert t.status == "open" and t.quantity == 5
    assert db.scalar(select(func.count()).select_from(Order)) == 0 and db.scalar(select(func.count()).select_from(Position)) == 0
    assert run(w.poll_candles()) == 0                        # cursor advanced: nothing is processed twice


def test_old_candles_only_warm_indicators_never_trade(db, env):
    ins, make, worker, price = env
    make("paper")
    candle(db, ins, 0, 99)
    w = worker(START + timedelta(minutes=1, seconds=5))
    w.refresh_specs()
    end = candle(db, ins, 1, 105)                            # would trigger a BUY...
    w.now = lambda: end + timedelta(minutes=30)              # ...but the worker "woke up" 30 min later
    assert run(w.poll_candles()) == 0 and w.stats["catchup_skipped"] == 1
    assert db.scalar(select(func.count()).select_from(TradeSignal)) == 0 and db.scalar(select(func.count()).select_from(PaperTrade)) == 0
    assert w.runner.history[("1001", "1m")][-1].close == D("105.0000")   # but the data was kept


def test_manual_strategy_stores_signal_for_approval_only(db, env):
    ins, make, worker, price = env
    make("manual")
    candle(db, ins, 0, 99)
    w = worker(START + timedelta(minutes=1)); w.refresh_specs()
    end = candle(db, ins, 1, 102)
    w.now = lambda: end + timedelta(seconds=5)
    run(w.poll_candles())
    sig = db.scalar(select(TradeSignal))
    assert sig.status == "new" and sig.side == "BUY"
    assert db.scalar(select(func.count()).select_from(Order)) == 0 and db.scalar(select(func.count()).select_from(PaperTrade)) == 0


def test_auto_strategy_goes_through_execution_engine_on_mock_broker(db, env):
    ins, make, worker, price = env
    make("auto")
    candle(db, ins, 0, 99)
    w = worker(START + timedelta(minutes=1)); w.refresh_specs()
    end = candle(db, ins, 1, 102)
    w.now = lambda: end + timedelta(seconds=5)
    price(100, w.now().astimezone(timezone.utc))
    run(w.poll_candles())
    o = db.scalar(select(Order))
    assert o.status == "FILLED" and o.quantity == 5
    sig = db.scalar(select(TradeSignal))
    assert sig.status == "submitted" and o.idempotency_key == db.scalar(select(TradeSignal)).dedupe_key
    assert db.scalar(select(Position)).quantity == 5 and w.stats["auto_sent"] == 1
    assert db.scalar(select(func.count()).select_from(PaperTrade)) == 0


def test_auto_blocked_by_stale_price_and_kill_switch_is_seen_by_long_lived_session(db, env, user):
    ins, make, worker, price = env
    make("auto")
    candle(db, ins, 0, 99)
    w = worker(START + timedelta(minutes=1)); w.refresh_specs()
    end = candle(db, ins, 1, 102)
    w.now = lambda: end + timedelta(seconds=5)
    price(100, w.now().astimezone(timezone.utc) - timedelta(minutes=10))   # stale
    run(w.poll_candles())
    assert db.scalar(select(func.count()).select_from(Order)) == 0
    sig = db.scalar(select(TradeSignal))
    assert sig.status == "blocked" and "STALE" in str(sig.reason["blocked"]["codes"])
    # kill switch flipped by the API process (another session) must be visible here after a cycle's expire_all
    from sqlalchemy import text
    db.execute(text("UPDATE risk_settings SET kill_switch = true")); db.commit()
    w.db.expire_all()
    from app.services import risk_service
    assert risk_service.get_settings(db, user).kill_switch is True


def test_paper_position_survives_restart(db, env):
    ins, make, worker, price = env
    s, v = make("paper", stop_loss_pct=2, target_pct=5)
    candle(db, ins, 0, 99)
    w = worker(START + timedelta(minutes=1)); w.refresh_specs()
    end = candle(db, ins, 1, 102)
    w.now = lambda: end + timedelta(seconds=5)
    price(102, w.now().astimezone(timezone.utc))
    run(w.poll_candles())
    cash_before = w.trader.account.cash
    w2 = worker(w.now()); w2.refresh_specs()                 # "restart"
    pos = w2.trader.account.positions[("NSE", "DEMOA")]
    assert pos.qty == 5 and pos.stop is not None and pos.target is not None
    assert abs(w2.trader.account.cash - cash_before) < D("50")         # derived cash is close (entry costs are not persisted)
    # paper stop-loss fires from the shared price table
    price(pos.avg_price * D("0.97"), w2.now().astimezone(timezone.utc))
    w2.poll_prices()
    assert db.scalar(select(PaperTrade)).status == "closed"


def test_cycle_reports_heartbeat_and_python_strategies_are_not_run(db, env):
    ins, make, worker, price = env
    s, _ = make("paper")
    s2 = Strategy(name="py", kind="python", execution_mode="paper", is_active=True); db.add(s2); db.commit()
    w = worker(START)
    run(w.cycle(0))
    from app.services import heartbeat
    assert "running 1 strategies" in heartbeat.last_beats(db)["strategy_loop"]["message"]
