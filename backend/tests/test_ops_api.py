from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from app.models import AuditLog, BrokerAccount, Instrument, Order, SystemEvent, Trade
from app.services import heartbeat


@pytest.fixture
def ac(client, user, db):
    r = client.post("/api/v1/auth/login", json={"email": "me@example.com", "password": "correct-horse-battery"})
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return client


def seed(db):
    acc = BrokerAccount(user_id=db.scalars(__import__("sqlalchemy").select(__import__("app.models", fromlist=["User"]).User)).first().id,
                        broker="mock", client_id="x")
    db.add(acc); ins = Instrument(exchange="NSE", symbol="=EVIL", broker_token="9"); db.add(ins); db.flush()
    now = datetime.now(timezone.utc)
    for n, (side, pnl) in enumerate([("BUY", 0), ("SELL", 100), ("SELL", -40)]):
        o = Order(idempotency_key=f"k{n}-00000000", broker_account_id=acc.id, instrument_id=ins.id, side=side, order_type="MARKET",
                  quantity=5, filled_quantity=5, status="FILLED")
        db.add(o); db.flush()
        db.add(Trade(order_id=o.id, side=side, quantity=5, price=D(100), realized_pnl=D(pnl), executed_at=now))
    db.commit()


def test_ops_endpoints_require_auth(client):
    for p in ("/reports/summary", "/reports/trades.csv", "/reports/orders.csv", "/system/status", "/system/events", "/audit-logs", "/settings"):
        assert client.get("/api/v1" + p).status_code == 401, p


def test_summary_aggregates_and_labels_gross(ac, db):
    seed(db)
    r = ac.get("/api/v1/reports/summary").json()
    assert r["trades"] == 3 and r["realized_pnl"] == "60.00" or D(r["realized_pnl"]) == 60
    assert r["wins"] == 1 and r["losses"] == 1 and r["win_rate_pct"] == 50.0
    assert "gross" in r["note"].lower() and r["is_demo_data"] is True
    assert r["orders_by_status"]["FILLED"] == 3 and len(r["daily"]) == 1
    assert ac.get("/api/v1/reports/summary?from=2030-01-02&to=2030-01-01").status_code == 422
    assert ac.get("/api/v1/reports/summary?from=2020-01-01&to=2026-01-01").status_code == 422


def test_csv_export_neutralizes_formulas(ac, db):
    seed(db)
    r = ac.get("/api/v1/reports/trades.csv")
    assert r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    assert "'=EVIL" in r.text and ",=EVIL" not in r.text
    assert ac.get("/api/v1/reports/orders.csv").text.count("\n") == 4


def test_status_alerts_and_heartbeat(ac, db):
    s = ac.get("/api/v1/system/status").json()
    assert s["database"] and any("never reported" in a for a in s["alerts"])
    heartbeat.beat(db, "execution_loop")
    s = ac.get("/api/v1/system/status").json()
    assert s["workers"]["execution_loop"]["healthy"] and not any("worker" in a.lower() for a in s["alerts"])
    heartbeat.beat(db, "execution_loop", now=datetime.now(timezone.utc) - timedelta(minutes=10))
    assert any("stale" in a for a in ac.get("/api/v1/system/status").json()["alerts"])
    assert len(ac.get("/api/v1/system/events").json()["items"]) == 0       # heartbeats are not events


def test_audit_and_events_and_settings_never_expose_secrets(ac, db, monkeypatch):
    db.add(AuditLog(action="demo_action", detail={"a": 1})); db.add(SystemEvent(component="x", level="WARN", message="boom")); db.commit()
    assert ac.get("/api/v1/audit-logs?action=demo_action").json()["total"] == 1
    assert ac.get("/api/v1/system/events?level=warn").json()["items"][0]["message"] == "boom"
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "super-secret-token-value")
    from app.core import config
    config.get_settings.cache_clear()
    try:
        r = ac.get("/api/v1/settings")
        assert r.json()["credentials"]["dhan_access_token"] is True and "super-secret" not in r.text
    finally:
        monkeypatch.delenv("DHAN_ACCESS_TOKEN"); config.get_settings.cache_clear()


def test_market_worker_alerts_only_for_real_brokers(ac, db, monkeypatch):
    from app.core import config
    assert not any("Market worker" in a for a in ac.get("/api/v1/system/status").json()["alerts"])   # mock: no feed expected
    monkeypatch.setenv("BROKER", "dhan"); config.get_settings.cache_clear()
    try:
        assert any("never reported" in a and "Market" in a for a in ac.get("/api/v1/system/status").json()["alerts"])
        heartbeat.beat(db, "market_loop", "idle: no feed credentials configured")
        assert any("idle" in a for a in ac.get("/api/v1/system/status").json()["alerts"])
        heartbeat.beat(db, "market_loop", "streaming 2 instruments")
        assert not any("Market worker" in a for a in ac.get("/api/v1/system/status").json()["alerts"])
    finally:
        monkeypatch.setenv("BROKER", "mock"); config.get_settings.cache_clear()


def test_alert_when_active_strategy_has_no_worker(ac, db):
    from app.models import Strategy
    db.add(Strategy(name="a", kind="visual", execution_mode="paper", is_active=True)); db.commit()
    assert any("strategy worker has never reported" in a for a in ac.get("/api/v1/system/status").json()["alerts"])
    heartbeat.beat(db, "strategy_loop", "running 1 strategies")
    assert not any("strategy worker" in a.lower() for a in ac.get("/api/v1/system/status").json()["alerts"])


def test_broker_connection_view_and_test(ac, db, monkeypatch):
    c = ac.get("/api/v1/broker/connection").json()
    assert c["simulated"] and c["target"] == "mock" and c["capabilities"]["protective_orders"] and c["instruments"] == 0
    t = ac.post("/api/v1/broker/test").json()
    assert t["ok"] and t["account"]["client_id"] and "available" in t["account"]
    from app.core import config
    monkeypatch.setenv("BROKER", "dhan"); monkeypatch.setenv("DHAN_ENV", "sandbox")
    monkeypatch.setenv("DHAN_CLIENT_ID", ""); monkeypatch.setenv("DHAN_ACCESS_TOKEN", "")
    config.get_settings.cache_clear()
    try:
        c = ac.get("/api/v1/broker/connection").json()
        assert c["target"] == "sandbox" and not c["credentials"]["order_token"] and not c["capabilities"]["protective_orders"]
        t = ac.post("/api/v1/broker/test").json()
        assert t["ok"] is False and t["error"] and "token" not in t["error"].lower().replace("access token", "")
    finally:
        monkeypatch.setenv("BROKER", "mock"); config.get_settings.cache_clear()
    for p in ("/broker/connection",):
        pass


def test_broker_endpoints_require_auth(client):
    assert client.get("/api/v1/broker/connection").status_code == 401
    assert client.post("/api/v1/broker/test").status_code == 401


def test_alert_for_active_python_strategies_hidden_by_ui_flag(ac, db, python_ui, monkeypatch):
    from app.core import config
    from app.models import Strategy
    db.add(Strategy(name="py1", kind="python", execution_mode="paper", is_active=True)); db.commit()
    assert not any("Python" in a for a in ac.get("/api/v1/system/status").json()["alerts"])       # editor on: visible, no alert
    monkeypatch.setenv("PYTHON_UI_ENABLED", "false"); config.get_settings.cache_clear()
    assert any("hidden because PYTHON_UI_ENABLED=false" in a for a in ac.get("/api/v1/system/status").json()["alerts"])
