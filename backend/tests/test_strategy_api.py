import pytest
from sqlalchemy import text

from tests.test_pysandbox import GOOD
from tests.test_strategies import SIZING, cfg


@pytest.fixture
def auth_client(client, user):
    r = client.post("/api/v1/auth/login", json={"email": "me@example.com", "password": "correct-horse-battery"})
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    yield client
    from app.database.session import get_engine
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM strategy_python")); c.execute(text("DELETE FROM strategy_rules"))
        c.execute(text("UPDATE strategies SET current_version_id=NULL"))
        c.execute(text("ALTER TABLE strategy_versions DISABLE TRIGGER trg_strategy_versions_immutable"))
        c.execute(text("DELETE FROM strategy_versions"))
        c.execute(text("ALTER TABLE strategy_versions ENABLE TRIGGER trg_strategy_versions_immutable"))
        c.execute(text("DELETE FROM strategies"))


def test_requires_auth(client):
    assert client.get("/api/v1/strategies").status_code == 401
    assert client.post("/api/v1/strategy-builder/validate", json={"config": {}}).status_code == 401


def test_validate_endpoint(auth_client):
    r = auth_client.post("/api/v1/strategy-builder/validate", json={"config": cfg()}).json()
    assert r["valid"] and r["timeframes"] == ["15m"]
    r = auth_client.post("/api/v1/strategy-builder/validate", json={"config": cfg(exchange="X")}).json()
    assert not r["valid"] and r["errors"]


def test_lifecycle_versioning_and_audit(auth_client):
    c = auth_client
    r = c.post("/api/v1/strategies", json={"config": cfg(name="s1")})
    assert r.status_code == 201 and r.json()["version"] == 1
    sid = r.json()["id"]
    assert c.post("/api/v1/strategies", json={"config": cfg(name="s1")}).status_code == 409
    assert c.post(f"/api/v1/strategies/{sid}/versions", json={"config": cfg(name="s1")}).status_code == 409  # no change
    r = c.post(f"/api/v1/strategies/{sid}/versions", json={"config": cfg(name="s1", stop_loss_pct=2)})
    assert r.status_code == 201 and r.json()["version"] == 2 and r.json()["config"]["stop_loss_pct"] == 2
    assert c.post(f"/api/v1/strategies/{sid}/pause").status_code == 409  # not active
    assert c.post(f"/api/v1/strategies/{sid}/activate").json()["status"] == "running"
    assert c.post(f"/api/v1/strategies/{sid}/pause").json()["status"] == "paused"
    assert c.post(f"/api/v1/strategies/{sid}/resume").json()["status"] == "running"
    # new version deactivates: must be re-activated deliberately
    c.post(f"/api/v1/strategies/{sid}/versions", json={"config": cfg(name="s1", stop_loss_pct=3)})
    assert c.get(f"/api/v1/strategies/{sid}").json()["status"] == "inactive"
    lst = c.get("/api/v1/strategies?page=1&page_size=5").json()
    assert lst["total"] == 1 and lst["items"][0]["version"] == 3
    from app.database.session import get_engine
    with get_engine().connect() as conn:
        acts = [r[0] for r in conn.execute(text("select action from audit_logs where action like 'strategy_%'"))]
    assert "strategy_activated" in acts and acts.count("strategy_version_created") == 2


def test_unknown_mode_and_invalid_rejected(auth_client):
    assert auth_client.post("/api/v1/strategies", json={"config": cfg(execution_mode="turbo")}).status_code == 422
    assert auth_client.post("/api/v1/strategies", json={"config": cfg(entry=None)}).status_code == 422


def test_predefined_build_and_save(auth_client):
    r = auth_client.post("/api/v1/strategy-builder/predefined", json={
        "key": "macd", "exchange": "NSE", "symbol": "DEMOA", "position_sizing": SIZING})
    assert r.status_code == 200
    assert auth_client.post("/api/v1/strategies", json={"config": r.json()}).status_code == 201
    assert auth_client.post("/api/v1/strategy-builder/predefined", json={
        "key": "nope", "exchange": "NSE", "symbol": "X", "position_sizing": SIZING}).status_code == 422


def test_python_strategy_saved_validated_and_tested(python_ui, auth_client):
    c = auth_client
    py_cfg = cfg(kind="python", name="py1", entry=None, python_timeframes=["5m"])
    assert c.post("/api/v1/strategies", json={"config": py_cfg}).status_code == 422  # no source
    bad = c.post("/api/v1/strategies", json={"config": py_cfg, "source": "import os\n" + GOOD})
    assert bad.status_code == 422
    ok = c.post("/api/v1/strategies", json={"config": py_cfg, "source": GOOD})
    assert ok.status_code == 201 and ok.json()["source"] == GOOD
    v = c.post("/api/v1/python-strategies/validate", json={"source": "import os"}).json()
    assert not v["valid"] and v["issues"]
    t = c.post("/api/v1/python-strategies/test-run", json={"source": GOOD, "timeframes": ["5m"]}).json()
    assert t["ok"] and t["demo_data"] and t["action"] in ("BUY", "HOLD")
    t = c.post("/api/v1/python-strategies/test-run", json={"source": "class TradingStrategy:\n    def generate_signal(self, market_data):\n        while True:\n            pass\n", "timeframes": ["5m"]}).json()
    assert not t["ok"]


def test_python_ui_is_off_by_default_and_blocks_python_everywhere(auth_client):
    c = auth_client
    assert c.get("/api/v1/system/health").json()["python_ui_enabled"] is False
    assert c.post("/api/v1/python-strategies/validate", json={"source": GOOD}).status_code == 404
    assert c.post("/api/v1/python-strategies/test-run", json={"source": GOOD}).status_code == 404
    r = c.post("/api/v1/strategies", json={"config": cfg(name="py", kind="python", python_timeframes=["5m"], entry=None), "source": GOOD})
    assert r.status_code == 403 and "disabled" in r.text
    assert c.post("/api/v1/strategies", json={"config": cfg(name="visual-ok")}).status_code == 201      # everything else unaffected


def test_python_ui_on_exposes_flag_and_allows_python(python_ui, auth_client):
    assert auth_client.get("/api/v1/system/health").json()["python_ui_enabled"] is True
    assert auth_client.post("/api/v1/python-strategies/validate", json={"source": GOOD}).status_code == 200

