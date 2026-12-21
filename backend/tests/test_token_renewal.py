import asyncio
import base64
import json
import os
import stat
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography.fernet import Fernet

from app.brokers.base import BrokerAuthError, BrokerError
from app.brokers.dhan import tokens
from app.core.config import Settings
from app.services import heartbeat
from app.workers import token_renewal
from tests.test_ops_api import ac  # noqa: F401

NOW = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)


def jwt(exp: datetime) -> str:
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{b({'alg': 'HS256'})}.{b({'exp': int(exp.timestamp())})}.sig-sig-sig"


OLD = jwt(NOW + timedelta(hours=2))      # inside the 6 h renewal window
NEW_EXP = NOW + timedelta(hours=24)
NEW = jwt(NEW_EXP)


@pytest.fixture
def cfg(tmp_path):
    return Settings(_env_file=None, broker="dhan", dhan_env="production", live_trading_enabled=True, dhan_client_id="C1",
                    dhan_access_token=OLD, token_store_dir=str(tmp_path), encryption_key=Fernet.generate_key().decode())


def handler(status=200, body=None, seen=None):
    def h(req: httpx.Request):
        if seen is not None:
            seen.append(req)
        return httpx.Response(status, json=body if body is not None else {"dhanClientId": "C1", "accessToken": NEW, "expiryTime": NEW_EXP.isoformat()})
    return httpx.MockTransport(h)


def run(c):
    return asyncio.run(c)


# ------------------------------------------------------------------ expiry + resolution
def test_expiry_read_from_jwt_and_status_windows(cfg):
    assert tokens.jwt_expiry(OLD) == NOW + timedelta(hours=2)
    assert tokens.jwt_expiry("not-a-jwt") is None
    assert tokens.status("order", cfg, NOW)["state"] == "expiring"
    assert tokens.status("order", cfg, NOW - timedelta(hours=10))["state"] == "valid"
    assert tokens.status("order", cfg, NOW + timedelta(hours=3))["state"] == "expired"
    plain = cfg.model_copy(update={"dhan_access_token": "x" * 40})
    assert tokens.status("order", plain, NOW)["state"] == "unknown"
    assert tokens.status("feed", cfg, NOW)["state"] == "missing"
    assert "token" not in json.dumps(tokens.status("order", cfg, NOW)).lower().replace("remaining", "")


# ------------------------------------------------------------------ renewal
def test_renew_calls_documented_endpoint_and_persists_encrypted_0600(cfg, tmp_path):
    seen = []
    c = run(tokens.renew("order", cfg, transport=handler(seen=seen), now=NOW))
    req = seen[0]
    assert req.method == "GET" and str(req.url) == "https://api.dhan.co/v2/RenewToken"
    assert req.headers["access-token"] == OLD and req.headers["dhanClientId"] == "C1"
    assert c.token == NEW and c.expires_at == NEW_EXP
    f = tmp_path / "dhan_order.token"
    assert stat.S_IMODE(os.stat(f).st_mode) == 0o600
    assert NEW.encode() not in f.read_bytes() and b"accessToken" not in f.read_bytes()   # encrypted at rest
    r = tokens.resolve("order", cfg)
    assert r.token == NEW and r.source == "renewed" and tokens.status("order", cfg, NOW)["state"] == "valid"
    assert NEW not in repr(r)                                                              # never in reprs


def test_second_renewal_uses_the_renewed_token(cfg):
    run(tokens.renew("order", cfg, transport=handler(), now=NOW))
    seen = []
    run(tokens.renew("order", cfg, transport=handler(seen=seen), now=NOW + timedelta(hours=20)))
    assert seen[0].headers["access-token"] == NEW


def test_operator_changing_env_token_beats_a_stale_stored_one(cfg):
    run(tokens.renew("order", cfg, transport=handler(), now=NOW))
    fresh = cfg.model_copy(update={"dhan_access_token": jwt(NOW + timedelta(hours=23))})
    r = tokens.resolve("order", fresh)
    assert r.source == "env" and r.token == fresh.dhan_access_token


def test_expired_token_is_not_sent_and_needs_the_operator(cfg):
    with pytest.raises(BrokerAuthError, match="expired"):
        run(tokens.renew("order", cfg, transport=handler(), now=NOW + timedelta(hours=3)))


@pytest.mark.parametrize("status,exc", [(401, BrokerAuthError), (403, BrokerAuthError), (429, BrokerError), (500, BrokerError)])
def test_http_failures_map_to_errors_and_change_nothing(cfg, status, exc):
    with pytest.raises(exc) as e:
        run(tokens.renew("order", cfg, transport=handler(status, {"accessToken": NEW}), now=NOW))
    assert NEW not in str(e.value) and OLD not in str(e.value)
    assert tokens.resolve("order", cfg).source == "env"


@pytest.mark.parametrize("body", [{}, {"accessToken": ""}, {"accessToken": "bad token!"}, {"accessToken": NEW, "dhanClientId": "OTHER"}, []])
def test_unexpected_responses_are_refused_and_nothing_is_stored(cfg, body):
    with pytest.raises(BrokerError):
        run(tokens.renew("order", cfg, transport=handler(200, body), now=NOW))
    assert tokens.resolve("order", cfg).source == "env"


def test_network_error_message_has_no_details(cfg):
    def boom(req): raise httpx.ConnectError("dns " + OLD)
    with pytest.raises(BrokerError) as e:
        run(tokens.renew("order", cfg, transport=httpx.MockTransport(boom), now=NOW))
    assert OLD not in str(e.value) and "ConnectError" in str(e.value)


def test_missing_expiry_falls_back_conservatively(cfg):
    c = run(tokens.renew("order", cfg, transport=handler(200, {"dhanClientId": "C1", "accessToken": "t" * 30}), now=NOW))
    assert c.expires_at == NOW + tokens.FALLBACK_VALIDITY


def test_naive_expiry_is_read_as_ist(cfg):
    c = run(tokens.renew("order", cfg, transport=handler(200, {"dhanClientId": "C1", "accessToken": NEW, "expiryTime": "2026-12-22 15:30:00"}), now=NOW))
    assert c.expires_at == datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)


def test_corrupt_or_foreign_store_is_ignored(cfg, tmp_path):
    (tmp_path / "dhan_order.token").write_bytes(b"garbage")
    assert tokens.resolve("order", cfg).source == "env"
    run(tokens.renew("order", cfg, transport=handler(), now=NOW))
    other = cfg.model_copy(update={"encryption_key": Fernet.generate_key().decode()})   # different key cannot read it
    assert tokens.resolve("order", other).source == "env"


# ------------------------------------------------------------------ set_token / validate
def test_set_token_stores_operator_token_and_validate_uses_profile(cfg):
    seen = []
    run(tokens.validate("C1", NEW, transport=handler(200, {"dhanClientId": "C1"}, seen)))
    assert str(seen[0].url) == "https://api.dhan.co/v2/profile" and seen[0].headers["access-token"] == NEW
    with pytest.raises(BrokerAuthError):
        run(tokens.validate("C1", NEW, transport=handler(401, {})))
    c = tokens.set_token("order", cfg, NEW, now=NOW)
    assert tokens.resolve("order", cfg).token == NEW and c.expires_at == NEW_EXP
    with pytest.raises(ValueError):
        tokens.set_token("order", cfg, "not a token!")


def test_cli_reads_token_from_stdin_validates_then_stores(cfg, monkeypatch, capsys):
    from app.tools import set_token as cli
    monkeypatch.setattr(cli, "get_settings", lambda: cfg)
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(NEW + "\n"))

    async def ok(cid, tok, **kw): return None
    monkeypatch.setattr(tokens, "validate", ok)
    assert cli.main(["order"]) == 0
    assert tokens.resolve("order", cfg).token == NEW
    assert NEW not in capsys.readouterr().out
    assert cli.main(["bogus"]) == 2

    async def rejected(cid, tok, **kw): raise BrokerAuthError("Dhan rejected this token (invalid or expired)")
    monkeypatch.setattr(tokens, "validate", rejected)
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("y" * 40 + "\n"))
    assert cli.main(["order"]) == 1


# ------------------------------------------------------------------ renewer
def test_renewer_renews_inside_window_and_reports(cfg):
    msg = run(token_renewal.check_once(cfg, now=NOW, transport=handler()))
    assert "order: valid 24.0h (renewed)" in msg
    assert "(renewed)" not in run(token_renewal.check_once(cfg, now=NOW, transport=handler(500)))   # nothing left to renew


def test_renewer_reports_failures_and_expired(cfg):
    assert "renewal failed, will retry" in run(token_renewal.check_once(cfg, now=NOW, transport=handler(500)))
    assert "RENEWAL REFUSED" in run(token_renewal.check_once(cfg, now=NOW, transport=handler(401)))
    assert "order: expired" in run(token_renewal.check_once(cfg, now=NOW + timedelta(hours=3), transport=handler()))


def test_renewer_enabled_roles(cfg):
    assert token_renewal.roles_enabled(cfg) == ["order"]
    assert token_renewal.roles_enabled(cfg.model_copy(update={"dhan_env": "sandbox"})) == []
    assert token_renewal.roles_enabled(cfg.model_copy(update={"broker": "mock"})) == []
    both = cfg.model_copy(update={"dhan_feed_client_id": "F1", "dhan_feed_access_token": OLD})
    assert token_renewal.roles_enabled(both) == ["order", "feed"]
    assert token_renewal.roles_enabled(cfg.model_copy(update={"dhan_env": "sandbox", "dhan_feed_client_id": "F1", "dhan_feed_access_token": OLD})) == ["feed"]


# ------------------------------------------------------------------ consumers pick up the renewed token
def test_registry_and_feed_use_renewed_token(cfg):
    from app.brokers.dhan.feed import DhanMarketFeed
    from app.brokers.registry import get_broker
    run(tokens.renew("order", cfg, transport=handler(), now=NOW))
    assert get_broker("dhan", cfg)._token == NEW
    feed_cfg = cfg.model_copy(update={"dhan_feed_client_id": "F1", "dhan_feed_access_token": OLD})
    feed = DhanMarketFeed("F1", OLD, credentials=lambda: (lambda c: (c.client_id, c.token))(tokens.resolve("feed", feed_cfg)))
    assert OLD in feed._url()
    run(tokens.renew("feed", feed_cfg, transport=handler(200, {"dhanClientId": "F1", "accessToken": NEW, "expiryTime": NEW_EXP.isoformat()}), now=NOW))
    assert NEW in feed._url() and OLD not in feed._url()     # next reconnect uses the new token


# ------------------------------------------------------------------ API + alerts
def set_env(monkeypatch, tmp_path, token=OLD):
    for k, v in {"BROKER": "dhan", "DHAN_ENV": "production", "LIVE_TRADING_ENABLED": "true", "DHAN_CLIENT_ID": "C1",
                 "DHAN_ACCESS_TOKEN": token, "TOKEN_STORE_DIR": str(tmp_path)}.items():
        monkeypatch.setenv(k, v)
    from app.core import config
    config.get_settings.cache_clear()


def test_connection_view_status_alerts_and_renew_endpoint(ac, db, monkeypatch, tmp_path):
    from app.core import config
    now = datetime.now(timezone.utc)
    soon, new_exp = jwt(now + timedelta(hours=2)), now + timedelta(hours=24)
    set_env(monkeypatch, tmp_path, soon)
    try:
        c = ac.get("/api/v1/broker/connection").json()
        assert c["tokens"]["order"]["state"] == "expiring" and c["tokens"]["renewal_enabled"] and soon not in json.dumps(c)
        assert any("expires in" in a for a in ac.get("/api/v1/system/status").json()["alerts"])
        # renew now through the API: documented call is mocked at the transport level
        real = httpx.AsyncClient
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**{**kw, "transport": handler(200, {"dhanClientId": "C1", "accessToken": jwt(new_exp), "expiryTime": new_exp.isoformat()})}))
        r = ac.post("/api/v1/broker/token/renew").json()
        assert r["ok"] and r["token"]["state"] == "valid" and jwt(new_exp) not in json.dumps(r)
        assert not any("token" in a.lower() for a in ac.get("/api/v1/system/status").json()["alerts"])
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**{**kw, "transport": handler(401, {})}))
        # still valid (renewed) so the call goes out and Dhan rejects it
        r = ac.post("/api/v1/broker/token/renew").json()
        assert not r["ok"] and r["action_needed"]
    finally:
        for k in ("BROKER", "DHAN_ENV", "LIVE_TRADING_ENABLED", "DHAN_CLIENT_ID", "DHAN_ACCESS_TOKEN", "TOKEN_STORE_DIR"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv("BROKER", "mock"); monkeypatch.setenv("DHAN_ENV", "sandbox")
        monkeypatch.setenv("DHAN_CLIENT_ID", ""); monkeypatch.setenv("DHAN_ACCESS_TOKEN", "")
        config.get_settings.cache_clear()


def test_expired_token_raises_top_alert_and_renew_endpoint_refuses_non_production(ac, db, monkeypatch, tmp_path):
    from app.core import config
    set_env(monkeypatch, tmp_path, jwt(datetime.now(timezone.utc) - timedelta(hours=1)))
    try:
        a = ac.get("/api/v1/system/status").json()["alerts"]
        assert "EXPIRED" in a[0] and "set_token" in a[0]
    finally:
        monkeypatch.setenv("BROKER", "mock"); monkeypatch.setenv("DHAN_ENV", "sandbox")
        monkeypatch.setenv("DHAN_CLIENT_ID", ""); monkeypatch.setenv("DHAN_ACCESS_TOKEN", "")
        config.get_settings.cache_clear()
    assert ac.post("/api/v1/broker/token/renew").status_code == 409      # mock broker
