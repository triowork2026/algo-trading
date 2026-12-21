"""End to end on the simulator: store a strategy through the API -> live candles -> the strategy worker raises signals ->
auto execution places a protected BUY -> the exit rule sells -> position, trades, signals and reports all agree.
No real broker, no real money: BROKER=mock."""
import asyncio
from datetime import timedelta, timezone
from decimal import Decimal as D

import pytest
from sqlalchemy import func, select

import app.brokers.registry as reg
from app.brokers.registry import get_broker
from app.models import Order, Trade, TradeSignal
from tests.test_strategy_worker import START, candle, env, run  # noqa: F401  (fixtures + helpers)

STRATEGY = {
    "name": "e2e breakout", "exchange": "NSE", "symbol": "DEMOA", "execution_mode": "auto",
    "position_sizing": {"mode": "fixed_qty", "value": 5}, "stop_loss_pct": 5, "target_pct": 10,
    "entry": {"op": "AND", "conditions": [{"left": {"type": "indicator", "name": "close", "timeframe": "1m"},
                                           "operator": ">", "right": {"type": "value", "value": 100}}]},
    "exit": {"op": "AND", "conditions": [{"left": {"type": "indicator", "name": "close", "timeframe": "1m"},
                                          "operator": "<", "right": {"type": "value", "value": 98}}]},
}


@pytest.fixture
def api(client, user):
    r = client.post("/api/v1/auth/login", json={"email": "me@example.com", "password": "correct-horse-battery"})
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return client


def items(r):
    assert r.status_code == 200, r.text
    j = r.json()
    return j["items"] if isinstance(j, dict) else j


def test_stored_strategy_trades_live_candles_buy_then_sell_end_to_end(db, env, api):
    ins, _make, worker, price = env
    reg._MOCK = None
    broker = get_broker("mock")
    asyncio.run(broker.authenticate())

    # 1. the client stores the strategy and switches it on
    r = api.post("/api/v1/strategies", json={"config": STRATEGY})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert api.post(f"/api/v1/strategies/{sid}/activate").json()["status"] == "running"

    # 2. the worker picks it up and warms its indicators on history (no trading on history)
    candle(db, ins, 0, 99)
    w = worker(START + timedelta(minutes=1))
    w.refresh_specs()
    assert len(w.runner.specs) == 1 and w.runner.specs[0].mode == "auto"
    assert db.scalar(select(func.count()).select_from(Order)) == 0

    # 3. a live candle closes above 100 -> BUY signal -> auto order with a broker-resident stop/target
    end = candle(db, ins, 1, 102)
    w.now = lambda: end + timedelta(seconds=5)
    price(100, w.now().astimezone(timezone.utc))
    assert run(w.poll_candles()) == 1

    orders = items(api.get("/api/v1/orders"))
    assert len(orders) == 1
    buy = orders[0]
    assert buy["side"] == "BUY" and buy["status"] == "FILLED" and buy["quantity"] == 5
    o = db.scalar(select(Order))
    assert o.protection == "active" and o.stop_price == D("95.0000") and o.target_price == D("110.0000")
    sigs = items(api.get("/api/v1/signals"))
    assert [s["side"] for s in sigs] == ["BUY"] and sigs[0]["status"] == "submitted"
    pos = items(api.get("/api/v1/positions"))
    assert len(pos) == 1 and pos[0]["quantity"] == 5
    assert run(w.poll_candles()) == 0                       # nothing is processed twice
    assert db.scalar(select(func.count()).select_from(Order)) == 1

    # 4. the price falls and a candle closes below 98 -> exit rule -> SELL (protection cancelled first)
    broker.set_price("1001", 97)
    end2 = candle(db, ins, 2, 97)
    w.now = lambda: end2 + timedelta(seconds=5)
    price(97, w.now().astimezone(timezone.utc))
    assert run(w.poll_candles()) == 1

    db.expire_all()
    orders = {x.side: x for x in db.scalars(select(Order))}
    assert set(orders) == {"BUY", "SELL"} and orders["SELL"].status == "FILLED"
    assert orders["BUY"].protection == "cancelled"          # legs were removed before the exit, never left dangling
    assert sorted(s.side for s in db.scalars(select(TradeSignal))) == ["BUY", "SELL"]
    assert all(s.status == "submitted" for s in db.scalars(select(TradeSignal)))

    # 5. flat position, realized loss recorded, visible through the API and the CSV report
    assert all(p["quantity"] == 0 for p in items(api.get("/api/v1/positions"))) or items(api.get("/api/v1/positions")) == []
    trades = list(db.scalars(select(Trade).order_by(Trade.executed_at)))
    assert [t.side for t in trades] == ["BUY", "SELL"]
    assert trades[1].realized_pnl == D(97 - 100) * 5
    assert len(items(api.get("/api/v1/trades"))) == 2
    csv = api.get("/api/v1/reports/trades.csv?from=2026-01-05&to=2026-01-05")     # the simulated session's date
    assert csv.status_code == 200 and "DEMOA" in csv.text and "SELL" in csv.text
    summ = api.get("/api/v1/reports/summary?from=2026-01-05&to=2026-01-05").json()
    assert summ["trades"] == 2 and D(summ["realized_pnl"]) == D(-15) and summ["is_demo_data"]   # labelled as simulated data
    assert run(w.poll_candles()) == 0
    reg._MOCK = None


def test_paused_strategy_does_not_trade(db, env, api):
    ins, _make, worker, price = env
    reg._MOCK = None
    sid = api.post("/api/v1/strategies", json={"config": STRATEGY}).json()["id"]
    api.post(f"/api/v1/strategies/{sid}/activate")
    candle(db, ins, 0, 99)
    w = worker(START + timedelta(minutes=1))
    w.refresh_specs()
    assert api.post(f"/api/v1/strategies/{sid}/pause").json()["status"] == "paused"
    w.refresh_specs()                                       # the worker re-reads strategy state
    end = candle(db, ins, 1, 102)
    w.now = lambda: end + timedelta(seconds=5)
    price(100, w.now().astimezone(timezone.utc))
    run(w.poll_candles())
    assert db.scalar(select(func.count()).select_from(Order)) == 0 and db.scalar(select(func.count()).select_from(TradeSignal)) == 0
    reg._MOCK = None


def test_strategy_with_trailing_stop_places_a_trailing_bracket_and_the_api_shows_the_live_stop(db, env, api):
    ins, _make, worker, price = env
    reg._MOCK = None
    broker = get_broker("mock")
    asyncio.run(broker.authenticate())
    cfg = {**STRATEGY, "name": "e2e trailing", "trailing_stop_pct": 1}
    sid = api.post("/api/v1/strategies", json={"config": cfg}).json()["id"]
    assert api.post(f"/api/v1/strategies/{sid}/activate").json()["status"] == "running"
    candle(db, ins, 0, 99)
    w = worker(START + timedelta(minutes=1)); w.refresh_specs()
    end = candle(db, ins, 1, 102)
    w.now = lambda: end + timedelta(seconds=5)
    price(100, w.now().astimezone(timezone.utc))
    assert run(w.poll_candles()) == 1
    o = db.scalar(select(Order))
    assert o.protection == "active" and o.trail_jump == D("1.0000") and o.stop_price == D("95.0000")   # 1% of the 100 reference
    broker.set_price("1001", 104)                                  # +4 jumps (entry ~100) -> stop 99
    # the execution worker's reconcile reads the bracket at the broker and records the raised stop
    from app.core.config import Settings
    from app.execution.service import ExecutionService
    svc = ExecutionService(db, broker, settings=Settings(_env_file=None))
    asyncio.run(svc.sync_order(o))
    row = api.get("/api/v1/orders").json()["items"][0]
    assert row["trail_jump"] == "1.0000" and D(row["current_stop"]) > D("95") and row["stop_price"] == "95.0000"
    reg._MOCK = None
