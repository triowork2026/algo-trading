import asyncio

import pytest

from app.brokers.base import OrderRequest
from app.brokers.registry import get_broker
from app.core.config import Settings
from app.execution import compliance


@pytest.mark.parametrize("name", ["zerodha", "upstox"])
def test_zerodha_and_upstox_run_on_the_simulator(name):
    b = get_broker(name)
    assert b.name == name and b.is_mock and get_broker(name) is b and get_broker(name) is not get_broker("mock")
    asyncio.run(b.authenticate())
    tok = asyncio.run(b.get_instruments())[0]
    oid = asyncio.run(b.place_order(OrderRequest(tok.broker_token, tok.exchange, "BUY", 1, tag="sim-1")))
    assert asyncio.run(b.get_order_status(oid)).status == "FILLED"


@pytest.mark.parametrize("name", ["mock", "zerodha", "upstox"])
def test_simulated_brokers_are_never_classified_as_production(name):
    s = Settings(_env_file=None, broker=name, dhan_env="production", live_trading_enabled=True)
    assert s.is_simulated and compliance.target_of_settings(s) == "mock"
    assert compliance.check({}, s, "mock", "auto").allowed


def test_unknown_broker_refused_in_production_and_real_dhan_is_not_simulated():
    kw = dict(env="production", secret_key="x" * 40, encryption_key="k", cookie_secure=True, demo_mode=False)
    with pytest.raises(RuntimeError, match="unknown BROKER"):
        Settings(_env_file=None, broker="zerodah", **kw).assert_production_safe()
    s = Settings(_env_file=None, broker="dhan", dhan_env="sandbox")
    assert not s.is_simulated and compliance.target_of_settings(s) == "sandbox"
    assert compliance.target_of_settings(Settings(_env_file=None, broker="dhan", dhan_env="production")) == "production"


def test_broker_status_labels_simulation(client, user, monkeypatch):
    from app.core import config
    monkeypatch.setenv("BROKER", "zerodha"); config.get_settings.cache_clear()
    try:
        r = client.post("/api/v1/auth/login", json={"email": "me@example.com", "password": "correct-horse-battery"})
        client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        j = client.get("/api/v1/broker/status").json()
        assert j["broker"] == "zerodha" and j["is_mock"] and "simulator" in j["note"]
    finally:
        monkeypatch.setenv("BROKER", "mock"); config.get_settings.cache_clear()
