def login(client, pw="correct-horse-battery"):
    return client.post("/api/v1/auth/login", json={"email": "me@example.com", "password": pw})


def test_health(client):
    r = client.get("/api/v1/system/health")
    assert r.status_code == 200 and r.json()["live_trading_enabled"] is False


def test_login_ok_and_me(client, user):
    r = login(client)
    assert r.status_code == 200
    assert "HttpOnly" in r.headers["set-cookie"]
    assert client.get("/api/v1/auth/me").json() == {"email": "me@example.com"}


def test_login_bad_password(client, user):
    assert login(client, "wrong").status_code == 401


def test_me_requires_auth(client):
    assert client.get("/api/v1/auth/me").status_code == 401


def test_csrf_required_on_mutation(client, user):
    csrf = login(client).json()["csrf_token"]
    assert client.post("/api/v1/auth/logout").status_code == 403
    assert client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200


def test_rate_limit(client, user):
    for _ in range(5):
        assert login(client, "bad").status_code == 401
    assert login(client).status_code == 429


def test_strategy_versions_immutable(db):
    import pytest
    from sqlalchemy.exc import DBAPIError
    from app.models import Strategy, StrategyVersion
    s = Strategy(name="t", kind="visual")
    db.add(s); db.flush()
    v = StrategyVersion(strategy_id=s.id, version=1, config={}, config_hash="x")
    db.add(v); db.commit()
    with pytest.raises(DBAPIError):
        db.execute(__import__("sqlalchemy").text("UPDATE strategy_versions SET config_hash='y'"))
    db.rollback()
    db.execute(__import__("sqlalchemy").text("ALTER TABLE strategy_versions DISABLE TRIGGER trg_strategy_versions_immutable"))
    db.execute(__import__("sqlalchemy").text("DELETE FROM strategy_versions")); db.execute(__import__("sqlalchemy").text("DELETE FROM strategies"))
    db.execute(__import__("sqlalchemy").text("ALTER TABLE strategy_versions ENABLE TRIGGER trg_strategy_versions_immutable"))
    db.commit()
