from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import text

from app.backtesting.costs import CostConfig
from app.market_data.candles import Candle
from app.market_data.sessions import IST, MarketCalendar
from app.paper_trading.engine import PaperAccount, PaperTrader
from app.risk.engine import RiskLimits
from app.strategies.evaluator import SignalResult
from app.strategies.schema import StrategyConfig
from tests.test_backtest import ZERO, close_gt
from tests.test_strategies import SIZING, cfg

CAL = MarketCalendar()
NOW = datetime(2026, 1, 5, 11, 0, tzinfo=IST)
LIM = RiskLimits(max_capital=D(100000), max_order_value=D(50000), max_daily_loss=D(2000), max_open_positions=2,
                 max_quantity=100, max_exposure=D(100000))
KEY = ("NSE", "DEMOA")


def trader(limits=LIM, cash=D(100000)):
    return PaperTrader(PaperAccount(D(cash), ZERO), lambda: limits, CAL)


def conf(**o):
    return StrategyConfig.model_validate(cfg(position_sizing={"mode": "fixed_qty", "value": 10}, **o))


def buy_sig(): return SignalResult("BUY", ["x"], {})
def sell_sig(): return SignalResult("SELL", ["x"], {})


def test_paper_buy_sell_pnl_and_state():
    t = trader()
    o = t.handle_signal(conf(), buy_sig(), D(100), 1.0, NOW, "k1")
    assert o.status == "filled" and t.account.cash == D(99000) and KEY in t.account.positions
    o = t.handle_signal(conf(), sell_sig(), D(110), 1.0, NOW + timedelta(minutes=5), "k2")
    assert o.status == "filled" and o.closed.pnl == D(100) and KEY not in t.account.positions
    assert t.account.equity() == D(100100)


def test_paper_goes_through_risk_engine():
    t = trader(RiskLimits())  # unconfigured -> fail closed
    o = t.handle_signal(conf(), buy_sig(), D(100), 1.0, NOW, "k1")
    assert o.status == "rejected" and "LIMITS_NOT_CONFIGURED" in o.decision.codes and not t.account.positions
    t = trader()
    assert t.handle_signal(conf(), buy_sig(), D(100), 99.0, NOW, "k1").decision.codes == ["STALE_PRICE"]
    assert t.handle_signal(conf(), sell_sig(), D(100), 1.0, NOW, "k3").decision.codes == ["SHORT_SELL"]
    t.handle_signal(conf(), buy_sig(), D(100), 1.0, NOW, "k4")
    assert "DUPLICATE_ORDER" in t.handle_signal(conf(), buy_sig(), D(100), 1.0, NOW + timedelta(seconds=3), "k5").decision.codes


def test_paper_stop_and_target_and_gap():
    t = trader()
    t.handle_signal(conf(stop_loss_pct=2, target_pct=5), buy_sig(), D(100), 1.0, NOW, "k1")
    assert t.account.on_price(KEY, D(101), NOW) is None
    ct = t.account.on_price(KEY, D(97), NOW)  # gapped through 98 -> fills at observed 97
    assert ct.reason == "stop_loss" and ct.exit_price == D(97) and ct.pnl == D(-30)
    t.handle_signal(conf(stop_loss_pct=2, target_pct=5), buy_sig(), D(100), 1.0, NOW + timedelta(minutes=2), "k2")
    assert t.account.on_price(KEY, D(106), NOW).reason == "target"


def test_paper_daily_loss_blocks_new_entries_but_not_exits():
    t = trader()
    t.handle_signal(conf(), buy_sig(), D(100), 1.0, NOW, "k1")
    t.account.positions[KEY].last_price = D(60)  # unrealised -400... use large size to cross limit
    t.account.positions[KEY].qty = 100
    t.account.positions[KEY].last_price = D(70)  # -3000 unrealised > 2000 limit
    other = conf(symbol="DEMOB", name="o")
    assert "DAILY_LOSS" in t.handle_signal(other, buy_sig(), D(100), 1.0, NOW + timedelta(minutes=2), "k2").decision.codes
    assert t.handle_signal(conf(), sell_sig(), D(70), 1.0, NOW + timedelta(minutes=3), "k3").status == "filled"


def test_paper_module_has_no_broker_imports():
    import pathlib, re
    for f in pathlib.Path("app/paper_trading").glob("*.py"):
        assert not re.search(r"app\.brokers|get_broker|place_order", f.read_text()), f


# ---- runner with DB: candle -> signal -> risk -> paper trade rows
def mk_candle(i, price):
    s = datetime(2026, 1, 5, 10, 0, tzinfo=IST) + timedelta(minutes=i)
    return Candle(s, s + timedelta(minutes=1), D(price), D(price), D(price), D(price), 10, True)


def test_runner_end_to_end_persists_signal_and_paper_trade(db):
    from app.models import Instrument, Strategy, StrategyVersion
    from app.strategies.runner import Spec, StrategyRunner
    from sqlalchemy import select
    s = Strategy(name="runner", kind="visual"); ins = Instrument(exchange="NSE", symbol="DEMOA", broker_token="1001")
    db.add_all([s, ins]); db.flush()
    config = close_gt(100, stop_loss_pct=2, position_sizing={"mode": "fixed_qty", "value": 10})
    v = StrategyVersion(strategy_id=s.id, version=1, config=config.model_dump(mode="json"), config_hash="h")
    db.add(v); db.commit()
    spec = Spec(s.id, v.id, ins.id, "1001", config, "paper")
    r = StrategyRunner(db, trader(), [spec])
    r.on_candle("1001", "1m", mk_candle(0, 99))
    assert r.outcomes == []
    r.on_candle("1001", "1m", mk_candle(1, 102))          # BUY signal
    r.on_candle("1001", "1m", mk_candle(1, 102))          # duplicate candle ignored
    assert [o.status for o in r.outcomes] == ["filled"]
    rows = db.execute(text("select status, quantity from paper_trades")).all()
    assert [tuple(x) for x in rows] == [("open", 10)]
    assert db.execute(text("select count(*) from trade_signals")).scalar() == 1
    assert db.execute(text("select count(*) from orders")).scalar() == 0   # paper never touches live tables
    r.on_tick("1001", D(95), NOW)                          # stop-loss
    row = db.execute(text("select status, pnl from paper_trades")).one()
    assert row.status == "closed" and row.pnl < 0
    for t in ("paper_trades", "trade_signals"):
        db.execute(text(f"DELETE FROM {t}"))
    db.execute(text("ALTER TABLE strategy_versions DISABLE TRIGGER trg_strategy_versions_immutable"))
    db.execute(text("DELETE FROM strategy_versions")); db.execute(text("ALTER TABLE strategy_versions ENABLE TRIGGER trg_strategy_versions_immutable"))
    db.execute(text("DELETE FROM strategies")); db.execute(text("DELETE FROM instruments")); db.commit()


# ---- API
@pytest.fixture
def ac(client, user):
    r = client.post("/api/v1/auth/login", json={"email": "me@example.com", "password": "correct-horse-battery"})
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    yield client
    from app.database.session import get_engine
    with get_engine().begin() as c:
        for t in ("backtest_runs", "paper_trades", "strategy_python", "strategy_rules"):
            c.execute(text(f"DELETE FROM {t}"))
        c.execute(text("UPDATE strategies SET current_version_id=NULL"))
        c.execute(text("ALTER TABLE strategy_versions DISABLE TRIGGER trg_strategy_versions_immutable"))
        c.execute(text("DELETE FROM strategy_versions"))
        c.execute(text("ALTER TABLE strategy_versions ENABLE TRIGGER trg_strategy_versions_immutable"))
        c.execute(text("DELETE FROM strategies")); c.execute(text("DELETE FROM instruments"))


def test_backtest_api_runs_and_labels_demo_data(ac):
    sid = ac.post("/api/v1/strategies", json={"config": cfg(name="bt", symbol="DEMOA", entry={"op": "AND", "conditions": [
        {"left": {"type": "indicator", "name": "ema", "period": 5, "timeframe": "5m"}, "operator": "crosses_above",
         "right": {"type": "indicator", "name": "ema", "period": 12, "timeframe": "5m"}}]})}).json()["id"]
    body = {"strategy_id": sid, "start": "2026-01-05", "end": "2026-01-16", "initial_capital": 100000, "slippage_bps": 5}
    r = ac.post("/api/v1/backtesting/run", json=body)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["metrics"]["is_demo_data"] and d["metrics"]["is_simulation"] and "disclaimer" in d["metrics"]
    assert d["metrics"]["total_trades"] == len(d["metrics"]["trades"]) and len(d["equity_curve"]) > 10
    assert ac.get(f"/api/v1/backtesting/runs/{d['id']}").json()["id"] == d["id"]
    assert ac.get("/api/v1/backtesting/runs").json()["total"] == 1
    for bad in ({**body, "end": "2025-01-01"}, {**body, "end": "2026-03-30"}, {**body, "initial_capital": 0},
                {**body, "strategy_id": "nope"}, {**body, "slippage_bps": -1}):
        assert ac.post("/api/v1/backtesting/run", json=bad).status_code in (404, 422), bad


def test_backtest_rejects_python_strategy(python_ui, ac):
    from tests.test_pysandbox import GOOD
    sid = ac.post("/api/v1/strategies", json={"config": cfg(kind="python", name="pyb", entry=None, python_timeframes=["5m"]),
                                              "source": GOOD}).json()["id"]
    r = ac.post("/api/v1/backtesting/run", json={"strategy_id": sid, "start": "2026-01-05", "end": "2026-01-06", "initial_capital": 1000})
    assert r.status_code == 422


def test_paper_api_empty_state_and_auth(client, ac):
    s = ac.get("/api/v1/paper-trading/summary").json()
    assert s["simulated"] and s["closed_trades"] == 0
    assert ac.get("/api/v1/paper-trading/trades").json()["items"] == []
