from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import text

from app.market_data.sessions import IST, MarketCalendar
from app.risk.engine import OrderIntent, RiskContext, RiskLimits, validate

CAL = MarketCalendar()
NOW = datetime(2026, 1, 5, 11, 0, tzinfo=IST)
LIM = RiskLimits(max_capital=D(100000), max_order_value=D(20000), max_daily_loss=D(5000), max_open_positions=3,
                 max_quantity=100, max_exposure=D(60000))


def order(side="BUY", qty=10, price="100", key="k1"):
    return OrderIntent("NSE", "AAA", side, qty, D(price), key)


def ctx(**kw):
    base = dict(now=NOW, calendar=CAL, price_age_s=1.0)
    base.update(kw)
    return RiskContext(**base)


def codes(limits, o, c):
    return validate(limits, o, c).codes


def test_clean_order_approved():
    assert validate(LIM, order(), ctx()).approved


def test_fail_closed_when_unconfigured():
    d = validate(RiskLimits(), order(), ctx())
    assert not d.approved and "LIMITS_NOT_CONFIGURED" in d.codes


@pytest.mark.parametrize("limits_kw,o,c,code", [
    (dict(kill_switch=True), order(), ctx(), "KILL_SWITCH"),
    ({}, order(qty=101), ctx(), "QTY_LIMIT"),
    ({}, order(qty=100, price="300"), ctx(), "ORDER_VALUE_LIMIT"),
    ({}, order(), ctx(capital_in_use=D(99999)), "CAPITAL_LIMIT"),
    ({}, order(), ctx(exposure=D(59500)), "EXPOSURE_LIMIT"),
    ({}, order(), ctx(open_positions=3), "MAX_POSITIONS"),
    ({}, order(), ctx(daily_pnl=D(-5000)), "DAILY_LOSS"),
    ({}, order(), ctx(price_age_s=11), "STALE_PRICE"),
    ({}, order(), ctx(price_age_s=None), "STALE_PRICE"),
    ({}, order(), ctx(broker_healthy=False), "BROKER_UNHEALTHY"),
    ({}, order(), ctx(seen_keys={"k1"}), "DUPLICATE_ORDER"),
    ({}, order(), ctx(recent_orders=[("x", "BUY", 10, NOW - timedelta(seconds=5))]), "DUPLICATE_ORDER"),
    (dict(allowed_instruments=("NSE:BBB",)), order(), ctx(), "INSTRUMENT_NOT_ALLOWED"),
    ({}, order(), ctx(now=NOW.replace(hour=9, minute=16)), "OUTSIDE_SESSION"),
    ({}, order(), ctx(now=NOW.replace(hour=15, minute=15)), "OUTSIDE_SESSION"),
    ({}, order(), ctx(now=NOW.replace(day=3)), "OUTSIDE_SESSION"),  # Saturday
    ({}, order(qty=0), ctx(), "INVALID_ORDER"),
])
def test_each_limit_blocks(limits_kw, o, c, code):
    lim = RiskLimits(**{**LIM.__dict__, **limits_kw})
    assert code in codes(lim, o, c)


def test_existing_position_does_not_count_against_max_positions():
    assert validate(LIM, order(), ctx(open_positions=3, held_qty=5)).approved


def test_old_duplicate_outside_window_ok():
    assert validate(LIM, order(), ctx(recent_orders=[("x", "BUY", 10, NOW - timedelta(seconds=60))])).approved


def test_exits_allowed_under_kill_switch_and_loss_limit_but_no_shorting():
    lim = RiskLimits(**{**LIM.__dict__, "kill_switch": True})
    assert validate(lim, order("SELL", 10), ctx(held_qty=10, daily_pnl=D(-99999))).approved
    assert "SHORT_SELL" in codes(lim, order("SELL", 11), ctx(held_qty=10))
    assert "SHORT_SELL" in codes(LIM, order("SELL", 1), ctx(held_qty=0))


def test_exit_still_checks_duplicate_and_session():
    assert "DUPLICATE_ORDER" in codes(LIM, order("SELL"), ctx(held_qty=10, seen_keys={"k1"}))
    assert "OUTSIDE_SESSION" in codes(LIM, order("SELL"), ctx(held_qty=10, now=NOW.replace(hour=20)))


def test_paper_source_skips_broker_health():
    o = OrderIntent("NSE", "AAA", "BUY", 10, D(100), "k", source="paper")
    assert validate(LIM, o, ctx(broker_healthy=False)).approved


# ---- API / service
@pytest.fixture
def ac(client, user):
    r = client.post("/api/v1/auth/login", json={"email": "me@example.com", "password": "correct-horse-battery"})
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    yield client
    from app.database.session import get_engine
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM risk_settings"))
        c.execute(text("UPDATE strategies SET current_version_id=NULL"))
        c.execute(text("ALTER TABLE strategy_versions DISABLE TRIGGER trg_strategy_versions_immutable"))
        c.execute(text("DELETE FROM strategy_rules")); c.execute(text("DELETE FROM strategy_versions"))
        c.execute(text("ALTER TABLE strategy_versions ENABLE TRIGGER trg_strategy_versions_immutable"))
        c.execute(text("DELETE FROM strategies")); c.execute(text("DELETE FROM system_events"))


def test_risk_api_defaults_fail_closed_and_update(ac):
    s = ac.get("/api/v1/risk/settings").json()
    assert s["kill_switch"] is False and "max_quantity" in s["unconfigured"]
    r = ac.put("/api/v1/risk/settings", json={"max_capital": 100000, "max_order_value": 20000, "max_daily_loss": 5000,
                                              "max_open_positions": 3, "max_quantity": 100, "max_exposure": 60000,
                                              "allowed_instruments": ["NSE:DEMOA"]})
    assert r.status_code == 200 and r.json()["unconfigured"] == []
    assert ac.put("/api/v1/risk/settings", json={"max_capital": -1}).status_code == 422
    assert ac.put("/api/v1/risk/settings", json={"session_start": "9:5"}).status_code == 422
    assert ac.put("/api/v1/risk/settings", json={"session_start": "16:00"}).status_code == 422
    assert ac.put("/api/v1/risk/settings", json={"allowed_instruments": ["junk"]}).status_code == 422
    # client cannot flip the kill switch through the settings endpoint
    assert ac.put("/api/v1/risk/settings", json={"kill_switch": True}).json()["kill_switch"] is False


def test_kill_switch_pauses_live_strategies_not_paper_and_needs_confirm_to_disable(ac):
    from tests.test_strategies import cfg
    a = ac.post("/api/v1/strategies", json={"config": cfg(name="live1", execution_mode="manual")}).json()["id"]
    b = ac.post("/api/v1/strategies", json={"config": cfg(name="paper1")}).json()["id"]
    for i in (a, b):
        ac.post(f"/api/v1/strategies/{i}/activate")
    r = ac.post("/api/v1/risk/kill-switch", json={"enabled": True}).json()
    assert r == {"kill_switch": True, "strategies_paused": 1}
    assert ac.get(f"/api/v1/strategies/{a}").json()["status"] == "paused"
    assert ac.get(f"/api/v1/strategies/{b}").json()["status"] == "running"
    assert ac.post("/api/v1/risk/kill-switch", json={"enabled": False}).status_code == 422
    assert ac.post("/api/v1/risk/kill-switch", json={"enabled": False, "confirm": True}).status_code == 200
    assert ac.get(f"/api/v1/strategies/{a}").json()["status"] == "paused"  # no silent auto-resume
    assert ac.get("/api/v1/risk/settings").json()["kill_switch"] is False
