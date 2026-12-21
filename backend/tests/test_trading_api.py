import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest
from sqlalchemy import select, text

from app.brokers.registry import get_broker
from app.execution.prices import prices
from app.models import Instrument, Order, Position, RiskSettings, TradeSignal
from tests.test_strategies import cfg


def run(c):
    return asyncio.run(c)


@pytest.fixture
def ac(client, user, db, monkeypatch):
    import app.brokers.registry as reg
    reg._MOCK = None                                    # fresh shared mock broker per test
    # inside the session window so the risk engine's clock check passes whenever the suite runs
    from app.market_data.sessions import IST
    fixed = datetime(2026, 1, 5, 11, 0, tzinfo=IST)
    import app.execution.service as es
    monkeypatch.setattr(es.ExecutionService, "__init__", _patched_init(es.ExecutionService.__init__, fixed))
    r = client.post("/api/v1/auth/login", json={"email": "me@example.com", "password": "correct-horse-battery"})
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    db.add(Instrument(exchange="NSE", symbol="DEMOA", broker_token="1001"))
    db.add(RiskSettings(user_id=user.id, max_capital=D(1000000), max_order_value=D(100000), max_daily_loss=D(50000),
                        max_open_positions=5, max_quantity=1000, max_exposure=D(1000000), compliance={}))
    db.commit()
    prices.set("1001", D("100"))
    yield client
    prices._p.clear()
    reg._MOCK = None


def _patched_init(orig, fixed):
    def init(self, *a, **kw):
        kw.setdefault("clock", lambda: fixed)
        orig(self, *a, **kw)
    return init


def order_body(**o):
    b = {"exchange": "NSE", "symbol": "DEMOA", "side": "BUY", "quantity": 10, "client_key": "key-00000001", "confirm": True}
    b.update(o)
    return b


def test_all_trading_endpoints_require_auth(client):
    for method, path in [("get", "/orders"), ("post", "/orders"), ("get", "/signals"), ("get", "/positions"),
                         ("get", "/holdings"), ("get", "/trades"), ("get", "/compliance"), ("put", "/compliance"),
                         ("post", "/orders/reconcile"), ("post", "/instruments/sync")]:
        assert getattr(client, method)("/api/v1" + path).status_code == 401, path


def test_manual_order_requires_confirmation_and_valid_input(ac):
    assert ac.post("/api/v1/orders", json=order_body(confirm=False)).status_code == 422
    for bad in (order_body(client_key="x"), order_body(quantity=0), order_body(side="HOLD"), order_body(order_type="LIMIT"),
                order_body(symbol="nope!")):
        assert ac.post("/api/v1/orders", json=bad).status_code == 422, bad
    assert ac.post("/api/v1/orders", json=order_body(symbol="MISSING")).status_code == 404


def test_manual_order_end_to_end_preview_fill_position_trade(ac):
    pv = ac.post("/api/v1/orders/preview", json=order_body()).json()
    assert pv["can_submit"] and pv["target"] == "mock"
    r = ac.post("/api/v1/orders", json=order_body())
    assert r.status_code == 201 and r.json()["status"] == "FILLED"
    oid = r.json()["id"]
    assert ac.post("/api/v1/orders", json=order_body()).json()["id"] == oid          # idempotent retry (double click)
    pos = ac.get("/api/v1/positions").json()["items"]
    assert pos[0]["symbol"] == "NSE:DEMOA" and pos[0]["quantity"] == 10
    assert ac.get("/api/v1/trades").json()["total"] == 1
    d = ac.get(f"/api/v1/orders/{oid}").json()
    assert [e["type"] for e in d["events"]][:2] == ["created", "submitted"]
    assert ac.get("/api/v1/orders?status=FILLED").json()["total"] == 1


def test_risk_block_returns_409_with_codes_and_no_broker_call(ac):
    r = ac.post("/api/v1/orders", json=order_body(quantity=5000))
    assert r.status_code == 409 and "QTY_LIMIT" in r.json()["detail"]["codes"]
    assert ac.get("/api/v1/orders").json()["total"] == 0
    assert run(get_broker("mock").get_orders()) == []


def test_exit_position_works_under_kill_switch(ac, db):
    ac.post("/api/v1/orders", json=order_body())
    assert ac.post("/api/v1/risk/kill-switch", json={"enabled": True}).status_code == 200
    assert ac.post("/api/v1/orders", json=order_body(client_key="key-00000002", quantity=5)).status_code == 409
    pid = ac.get("/api/v1/positions").json()["items"][0]["id"]
    assert ac.post(f"/api/v1/positions/{pid}/exit", json={"confirm": False}).status_code == 422
    r = ac.post(f"/api/v1/positions/{pid}/exit", json={"confirm": True})
    assert r.status_code == 200 and r.json()["status"] == "FILLED"
    assert ac.get("/api/v1/positions").json()["items"] == []


def test_unknown_order_flow_via_api(ac, db):
    get_broker("mock").fail_next_place = "timeout_lost"
    r = ac.post("/api/v1/orders", json=order_body(client_key="key-timeout01"))
    assert r.status_code == 201 and r.json()["status"] == "UNKNOWN" and r.json()["needs_attention"]
    oid = r.json()["id"]
    assert run(get_broker("mock").get_orders()) == []                                   # nothing resent
    assert ac.post(f"/api/v1/orders/{oid}/resolve", json={"outcome": "not_placed"}).status_code == 422   # needs confirm
    ok = ac.post(f"/api/v1/orders/{oid}/resolve", json={"outcome": "not_placed", "confirm": True})
    assert ok.status_code == 200 and ok.json()["status"] == "CANCELLED"
    assert ac.post(f"/api/v1/orders/{oid}/resolve", json={"outcome": "not_placed", "confirm": True}).status_code == 409


def test_cancel_and_sync_and_reconcile_endpoints(ac):
    r = ac.post("/api/v1/orders", json=order_body(order_type="LIMIT", price=50, client_key="key-limit001"))
    oid = r.json()["id"]
    assert r.json()["status"] in ("OPEN", "SUBMITTED")
    assert ac.post(f"/api/v1/orders/{oid}/sync").json()["status"] in ("OPEN", "SUBMITTED")
    assert ac.post(f"/api/v1/orders/{oid}/cancel").json()["status"] == "CANCELLED"
    assert ac.post(f"/api/v1/orders/{oid}/cancel").status_code == 409
    rec = ac.post("/api/v1/orders/reconcile").json()
    assert rec["orders"]["errors"] == 0 and rec["positions"]["discrepancies"] == []


def test_compliance_api_and_gate_report(ac):
    c = ac.get("/api/v1/compliance").json()
    assert c["target"] == "mock" and c["gate"]["auto"]["allowed"] and "not make trading permitted" in c["note"]
    assert ac.put("/api/v1/compliance", json={"bogus": 1}).status_code == 422
    assert ac.put("/api/v1/compliance", json={"broker_written_confirmation": True}).status_code == 422
    r = ac.put("/api/v1/compliance", json={"static_ip_registered": True, "static_ip": "203.0.113.5", "operator_acknowledged": True})
    assert r.status_code == 200 and r.json()["values"]["acknowledged_at"]


# ---- manual approval of strategy signals
def make_signal(db, mode="manual", age_s=0):
    from app.models import Strategy, StrategyVersion
    s = Strategy(name=f"sg-{mode}-{age_s}", kind="visual", execution_mode=mode)
    db.add(s); db.flush()
    v = StrategyVersion(strategy_id=s.id, version=1, config={"position_sizing": {"mode": "fixed_qty", "value": 7}}, config_hash="h")
    db.add(v); db.flush()
    ins = db.scalar(select(Instrument))
    sig = TradeSignal(strategy_version_id=v.id, instrument_id=ins.id, side="BUY", reason={"conditions": ["EMA(9,15m) > EMA(21,15m)"]},
                      candle_refs={"15m": "2026-01-05T10:45:00+05:30"}, dedupe_key=f"d{age_s}{mode}" * 8, status="new")
    db.add(sig); db.commit()
    if age_s:
        db.execute(text("UPDATE trade_signals SET created_at = now() - make_interval(secs => :a)"), {"a": age_s}); db.commit()
    return sig


def test_signal_preview_approve_reject_flow(ac, db):
    sig = make_signal(db)
    lst = ac.get("/api/v1/signals?status=new").json()["items"]
    assert lst[0]["reasons"] == ["EMA(9,15m) > EMA(21,15m)"] and lst[0]["candle_refs"]
    pv = ac.post(f"/api/v1/signals/{sig.id}/preview").json()
    assert pv["can_submit"] and pv["quantity"] == 7 and pv["risk"]["approved"]
    assert ac.post(f"/api/v1/signals/{sig.id}/approve", json={"confirm": False}).status_code == 422
    r = ac.post(f"/api/v1/signals/{sig.id}/approve", json={"confirm": True})
    assert r.status_code == 200 and r.json()["status"] == "FILLED" and r.json()["quantity"] == 7
    assert ac.post(f"/api/v1/signals/{sig.id}/approve", json={"confirm": True}).status_code == 409   # one approval only
    assert ac.get(f"/api/v1/signals?status=submitted").json()["total"] == 1
    sig2 = make_signal(db, age_s=1)
    assert ac.post(f"/api/v1/signals/{sig2.id}/reject").json()["status"] == "rejected"


def test_expired_signal_cannot_be_approved(ac, db):
    sig = make_signal(db, age_s=3600)
    pv = ac.post(f"/api/v1/signals/{sig.id}/preview").json()
    assert pv["expired"] and not pv["can_submit"]
    assert ac.post(f"/api/v1/signals/{sig.id}/approve", json={"confirm": True}).status_code == 409
    assert ac.get("/api/v1/orders").json()["total"] == 0


# ---- auto execution through the runner
def test_runner_auto_mode_executes_through_engine_and_blocks_when_gated(db, user):
    import app.brokers.registry as reg
    reg._MOCK = None
    from app.core.config import Settings
    from app.execution.auto import AutoExecutor
    from app.execution.service import ExecutionService
    from app.market_data.candles import Candle
    from app.market_data.sessions import IST, MarketCalendar
    from app.models import Strategy, StrategyVersion
    from app.paper_trading.engine import PaperAccount, PaperTrader
    from app.backtesting.costs import CostConfig
    from app.risk.engine import RiskLimits
    from app.strategies.runner import Spec, StrategyRunner
    from tests.test_backtest import close_gt
    ins = Instrument(exchange="NSE", symbol="DEMOA", broker_token="1001")
    db.add(ins); db.add(RiskSettings(user_id=user.id, max_capital=D(1000000), max_order_value=D(100000), max_daily_loss=D(50000),
                                     max_open_positions=5, max_quantity=1000, max_exposure=D(1000000), compliance={}))
    s = Strategy(name="auto1", kind="visual", execution_mode="auto"); db.add(s); db.flush()
    config = close_gt(100, execution_mode="auto", position_sizing={"mode": "fixed_qty", "value": 5})
    v = StrategyVersion(strategy_id=s.id, version=1, config=config.model_dump(mode="json"), config_hash="h"); db.add(v); db.commit()
    broker = get_broker("mock"); run(broker.authenticate())
    store = type(prices)(); store.set("1001", D("100"))
    fixed = datetime(2026, 1, 5, 11, 0, tzinfo=IST)
    svc = ExecutionService(db, broker, settings=Settings(_env_file=None), price_store=store, clock=lambda: fixed)
    auto = AutoExecutor(db, svc, user)
    spec = Spec(s.id, v.id, ins.id, "1001", config, "auto")
    handled = []

    def on_auto(sp, res, sid, key):
        handled.append(sid)
        run(auto.handle(sid, key))
    paper = PaperTrader(PaperAccount(D(1000), CostConfig()), lambda: RiskLimits(), MarketCalendar())
    r = StrategyRunner(db, paper, [spec], on_auto=on_auto, held_fn=lambda sp: svc.held_qty(run(svc.ensure_account(user)), sp.instrument_id) > 0)

    def candle(i, px):
        st = datetime(2026, 1, 5, 10, 0, tzinfo=IST) + timedelta(minutes=i)
        return Candle(st, st + timedelta(minutes=1), D(px), D(px), D(px), D(px), 1, True)
    r.on_candle("1001", "1m", candle(0, 99))
    r.on_candle("1001", "1m", candle(1, 102))                                          # BUY signal -> auto order
    assert len(handled) == 1 and db.scalar(select(Order)).status == "FILLED"
    assert db.scalar(select(Position)).quantity == 5 and db.scalar(select(TradeSignal)).status == "submitted"
    assert db.scalar(select(Order)).idempotency_key == db.scalar(select(TradeSignal)).dedupe_key
    # now production target without gate: auto must be blocked and recorded on the signal
    svc.target = "production"; svc.settings = Settings(_env_file=None, live_trading_enabled=True)
    r.on_candle("1001", "1m", candle(2, 90))                                           # (flat? still held) exit rule absent -> no signal
    assert len(handled) == 1
    db.execute(text("DELETE FROM positions")); db.commit()                              # pretend flat again
    r.on_candle("1001", "1m", candle(3, 105))
    sig = db.scalars(select(TradeSignal).order_by(TradeSignal.created_at.desc())).first()
    assert sig.status == "blocked" and sig.reason["blocked"]["stage"] == "compliance"
    assert db.scalar(select(text("count(*)")).select_from(text("orders"))) == 1          # still only the first order
    reg._MOCK = None


# ---- activation gates
def test_live_strategy_activation_gates(ac, monkeypatch):
    c = ac
    # protective orders unsupported -> refuse live strategy with SL/target
    sid = c.post("/api/v1/strategies", json={"config": cfg(name="live-sl", execution_mode="manual", stop_loss_pct=2)}).json()["id"]
    r = c.post(f"/api/v1/strategies/{sid}/activate")
    assert r.status_code == 409 and "protective" in r.json()["detail"]
    sid2 = c.post("/api/v1/strategies", json={"config": cfg(name="live-ok", execution_mode="auto")}).json()["id"]
    assert c.post(f"/api/v1/strategies/{sid2}/activate").status_code == 200           # mock target: not gated
    import app.execution.compliance as comp
    monkeypatch.setattr(comp, "target_of_settings", lambda s: "production")
    sid3 = c.post("/api/v1/strategies", json={"config": cfg(name="live-prod", execution_mode="auto")}).json()["id"]
    r = c.post(f"/api/v1/strategies/{sid3}/activate")
    assert r.status_code == 409 and "compliance gate" in r.json()["detail"]
    paper = c.post("/api/v1/strategies", json={"config": cfg(name="paper-ok")}).json()["id"]
    assert c.post(f"/api/v1/strategies/{paper}/activate").status_code == 200           # paper never gated


def test_postback_disabled_without_secret_and_never_trusts_payload(ac, db, monkeypatch):
    assert ac.post("/api/v1/orders/postback/anything", json={"orderId": "1"}).status_code == 404
    from app.core import config
    monkeypatch.setenv("POSTBACK_SECRET", "s3cret-value")
    config.get_settings.cache_clear()
    try:
        assert ac.post("/api/v1/orders/postback/wrong", json={"orderId": "1"}).status_code == 404
        r = ac.post("/api/v1/orders", json=order_body(order_type="LIMIT", price=50, client_key="key-post0001"))
        oid, boid = r.json()["id"], r.json()["broker_order_id"]
        # forged postback claiming a fill must not change anything: the engine re-fetches from the broker
        forged = {"orderId": boid, "orderStatus": "TRADED", "filled_qty": 10}
        assert ac.post("/api/v1/orders/postback/s3cret-value", json=forged).json() == {"ok": True, "matched": True}
        assert ac.get(f"/api/v1/orders/{oid}").json()["status"] in ("OPEN", "SUBMITTED")
        assert db.scalar(select(Position)) is None
        assert ac.post("/api/v1/orders/postback/s3cret-value", json={"orderId": "nope"}).json()["matched"] is False
    finally:
        monkeypatch.delenv("POSTBACK_SECRET")
        config.get_settings.cache_clear()
