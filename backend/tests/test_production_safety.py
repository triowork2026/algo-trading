import pytest

from app.core.config import Settings

GOOD = dict(env="production", secret_key="x" * 40, encryption_key="k", cookie_secure=True, demo_mode=False, broker="mock")


def s(**kw):
    return Settings(_env_file=None, **{**GOOD, **kw})


def test_good_production_config_passes():
    s().assert_production_safe()


@pytest.mark.parametrize("kw,msg", [
    ({"secret_key": "change-me-please"}, "SECRET_KEY"), ({"secret_key": "s" * 20}, "32"), ({"encryption_key": ""}, "ENCRYPTION_KEY"),
    ({"cookie_secure": False}, "COOKIE_SECURE"), ({"demo_mode": True}, "DEMO_MODE"),
    ({"live_trading_enabled": True, "broker": "mock"}, "real broker"),
    ({"broker": "dhan"}, "DHAN_CLIENT_ID"), ({"postback_secret": "tooshort"}, "POSTBACK_SECRET"),
])
def test_unsafe_production_config_refused(kw, msg):
    with pytest.raises(RuntimeError, match=msg):
        s(**kw).assert_production_safe()


def test_dev_config_is_not_blocked():
    Settings(_env_file=None, env="development", demo_mode=True).assert_production_safe()


def test_api_docs_hidden_in_production(monkeypatch):
    from app.core import config
    monkeypatch.setenv("ENV", "production"); monkeypatch.setenv("SECRET_KEY", "y" * 40); monkeypatch.setenv("ENCRYPTION_KEY", "k")
    monkeypatch.setenv("COOKIE_SECURE", "true"); monkeypatch.setenv("DEMO_MODE", "false")
    config.get_settings.cache_clear()
    try:
        from app.main import create_app
        assert create_app().openapi_url is None
    finally:
        config.get_settings.cache_clear()
