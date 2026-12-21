import pytest
from sqlalchemy import select

from app.brokers.registry import get_broker
from app.models import Instrument, Strategy, StrategyVersion, TradeSignal
from tests.test_strategies import cfg
from tests.test_trading_api import ac, order_body  # noqa: F401


def test_manual_protected_order_and_position_shows_protection(ac):
    body = order_body(stop_price="95", target_price="110", client_key="prot-000001")
    pv = ac.post("/api/v1/orders/preview", json=body).json()
    assert pv["can_submit"] and pv["protection_problems"] == []
    r = ac.post("/api/v1/orders", json=body)
    assert r.status_code == 201
    o = r.json()
    assert o["status"] == "FILLED" and o["protection"] == "active" and o["stop_price"] == "95.0000" and o["target_price"] == "110.0000"
    assert set(o["legs"]) == {"TARGET_LEG", "STOP_LOSS_LEG"}
    pos = ac.get("/api/v1/positions").json()["items"][0]
    assert pos["protection"] == "active" and pos["stop_price"] == "95.0000"
    # stop hit at the broker -> reconcile -> position closed, order shows stop_hit, trade recorded as SELL
    get_broker("mock").set_price("1001", 90)
    assert ac.post("/api/v1/orders/reconcile").json()["orders"]["synced"] >= 1
    assert ac.get(f"/api/v1/orders/{o['id']}").json()["protection"] == "stop_hit"
    assert ac.get("/api/v1/positions").json()["items"] == []
    sides = [t["side"] for t in ac.get("/api/v1/trades").json()["items"]]
    assert sorted(sides) == ["BUY", "SELL"]


def test_protection_input_validation(ac):
    assert ac.post("/api/v1/orders", json=order_body(stop_price="95", client_key="prot-000002")).status_code == 422   # need both
    assert ac.post("/api/v1/orders", json=order_body(side="SELL", stop_price="95", target_price="110", client_key="prot-000003")).status_code == 422
    r = ac.post("/api/v1/orders", json=order_body(stop_price="105", target_price="110", client_key="prot-000004"))
    assert r.status_code == 409 and "BAD_PROTECTION" in r.json()["detail"]["codes"]
    assert ac.get("/api/v1/orders").json()["total"] == 0


def test_unsupported_environment_blocks_protected_order_with_409(ac):
    get_broker("mock").supports_brackets = False
    r = ac.post("/api/v1/orders", json=order_body(stop_price="95", target_price="110", client_key="prot-000005"))
    assert r.status_code == 409 and r.json()["detail"]["codes"] == ["NO_BRACKET_SUPPORT"]
    assert ac.get("/api/v1/orders").json()["total"] == 0


def test_exit_position_cancels_protection_first(ac):
    ac.post("/api/v1/orders", json=order_body(stop_price="95", target_price="110", client_key="prot-000006"))
    pid = ac.get("/api/v1/positions").json()["items"][0]["id"]
    r = ac.post(f"/api/v1/positions/{pid}/exit", json={"confirm": True})
    assert r.status_code == 200 and r.json()["status"] == "FILLED"
    orders = ac.get("/api/v1/orders").json()["items"]
    assert {o["protection"] for o in orders} == {"cancelled", "none"}


def test_status_alerts_on_unprotected_positions(ac):
    o = ac.post("/api/v1/orders", json=order_body(stop_price="95", target_price="110", client_key="prot-000007")).json()
    b = get_broker("mock")
    for leg in ("TARGET_LEG", "STOP_LOSS_LEG"):
        import asyncio
        asyncio.run(b.cancel_bracket_leg(o["broker_order_id"], leg))
    ac.post("/api/v1/orders/reconcile")
    s = ac.get("/api/v1/system/status").json()
    assert s["orders"]["unprotected"] == 1 and "lost their protective" in s["alerts"][0]
    assert ac.get("/api/v1/orders").json()["items"][0]["needs_attention"] is True


# ---------------------------------------------------------------- strategies
def _signal_with_protection(db, sl=5, tp=10, mode="manual"):
    s = Strategy(name=f"p-{mode}", kind="visual", execution_mode=mode); db.add(s); db.flush()
    cf = {"position_sizing": {"mode": "fixed_qty", "value": 7}, "stop_loss_pct": sl, "target_pct": tp}
    v = StrategyVersion(strategy_id=s.id, version=1, config=cf, config_hash="h"); db.add(v); db.flush()
    ins = db.scalar(select(Instrument))
    sig = TradeSignal(strategy_version_id=v.id, instrument_id=ins.id, side="BUY", reason={"conditions": ["x"]}, candle_refs={},
                      dedupe_key="dk-protect-" + mode * 5, status="new")
    db.add(sig); db.commit()
    return sig


def test_signal_approval_places_bracket_from_strategy_percentages(ac, db):
    sig = _signal_with_protection(db)
    pv = ac.post(f"/api/v1/signals/{sig.id}/preview").json()
    assert pv["can_submit"] and pv["stop_price"] == "95.0000" and pv["target_price"] == "110.0000"
    r = ac.post(f"/api/v1/signals/{sig.id}/approve", json={"confirm": True})
    assert r.status_code == 200 and r.json()["protection"] == "active" and r.json()["quantity"] == 7
    assert r.json()["stop_price"] == "95.0000"


def test_live_strategy_with_stop_and_target_activation(ac, monkeypatch):
    # both required
    sid = ac.post("/api/v1/strategies", json={"config": cfg(name="only-sl", execution_mode="manual", stop_loss_pct=2)}).json()["id"]
    r = ac.post(f"/api/v1/strategies/{sid}/activate")
    assert r.status_code == 409 and "BOTH" in r.json()["detail"]
    # both -> allowed on a bracket-capable (simulated) broker
    sid = ac.post("/api/v1/strategies", json={"config": cfg(name="sl-tp", execution_mode="auto", stop_loss_pct=2, target_pct=4)}).json()["id"]
    assert ac.post(f"/api/v1/strategies/{sid}/activate").status_code == 200
    # unsupported environment (Dhan sandbox) -> refused, so a strategy can never silently run unprotected
    import app.execution.protection as p
    monkeypatch.setattr(p, "brackets_supported", lambda s: False)
    sid = ac.post("/api/v1/strategies", json={"config": cfg(name="sl-tp2", execution_mode="auto", stop_loss_pct=2, target_pct=4)}).json()["id"]
    r = ac.post(f"/api/v1/strategies/{sid}/activate")
    assert r.status_code == 409 and "unprotected" in r.json()["detail"]
    # paper strategies keep their simulated stop/target regardless
    sid = ac.post("/api/v1/strategies", json={"config": cfg(name="paper-sl", stop_loss_pct=2, target_pct=4)}).json()["id"]
    assert ac.post(f"/api/v1/strategies/{sid}/activate").status_code == 200


def test_auto_executor_places_protected_entry(db, user):
    import asyncio
    from datetime import datetime
    from decimal import Decimal as D
    from app.core.config import Settings
    from app.execution.auto import AutoExecutor
    from app.execution.prices import PriceStore
    from app.execution.service import ExecutionService
    from app.market_data.sessions import IST
    from app.models import Order, RiskSettings
    import app.brokers.registry as reg
    reg._MOCK = None
    db.add(Instrument(exchange="NSE", symbol="DEMOA", broker_token="1001"))
    db.add(RiskSettings(user_id=user.id, max_capital=D(1000000), max_order_value=D(100000), max_daily_loss=D(50000), max_open_positions=5,
                        max_quantity=1000, max_exposure=D(1000000), compliance={})); db.commit()
    sig = _signal_with_protection(db, mode="auto")
    broker = get_broker("mock"); asyncio.run(broker.authenticate())
    st = PriceStore(); st.set("1001", D("100"))
    svc = ExecutionService(db, broker, settings=Settings(_env_file=None), price_store=st, clock=lambda: datetime(2026, 1, 5, 11, 0, tzinfo=IST))
    asyncio.run(AutoExecutor(db, svc, user).handle(sig.id, sig.dedupe_key))
    o = db.scalar(select(Order))
    assert o.status == "FILLED" and o.protection == "active" and o.stop_price == D("95.0000") and sig.status == "submitted"
    reg._MOCK = None


def test_manual_order_with_trailing_stop_trails_at_the_broker(ac):
    body = order_body(stop_price="95", target_price="130", trail_jump="2", client_key="trail-00001")
    pv = ac.post("/api/v1/orders/preview", json=body).json()
    assert pv["can_submit"] and pv["protection_problems"] == []
    o = ac.post("/api/v1/orders", json=body).json()
    assert o["protection"] == "active" and o["trail_jump"] == "2.0000" and o["stop_price"] == "95.0000"
    get_broker("mock").set_price("1001", 109)                      # several jumps up: the broker raises the stop
    assert ac.post("/api/v1/orders/reconcile").json()["orders"]["synced"] >= 1
    o2 = ac.get(f"/api/v1/orders/{o['id']}").json()
    assert o2["stop_price"] == "95.0000" and float(o2["current_stop"]) > 95
    pos = ac.get("/api/v1/positions").json()["items"][0]
    assert pos["trail_jump"] == "2.0000" and float(pos["current_stop"]) > 95


def test_manual_trailing_input_validation(ac):
    assert ac.post("/api/v1/orders", json=order_body(trail_jump="2", client_key="trail-00002")).status_code == 422          # no stop/target
    assert ac.post("/api/v1/orders", json=order_body(stop_price="95", target_price="110", trail_jump="0", client_key="trail-00003")).status_code == 422
    r = ac.post("/api/v1/orders", json=order_body(stop_price="95", target_price="110", trail_jump="15", client_key="trail-00004"))
    assert r.status_code == 409 and "BAD_PROTECTION" in r.json()["detail"]["codes"]                                      # jump >= entry-to-target
    assert ac.get("/api/v1/orders").json()["total"] == 0
