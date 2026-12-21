from app.brokers.base import BrokerAdapter
from app.brokers.mock.adapter import MockBroker
from app.core.config import Settings, get_settings


def get_broker(name: str, settings: Settings | None = None) -> BrokerAdapter:
    s = settings or get_settings()
    if name == "mock":
        return MockBroker()
    if name == "dhan":
        from app.brokers.dhan.adapter import DhanBroker
        return DhanBroker(s.dhan_client_id, s.dhan_access_token, s.dhan_env,
                          allow_production=s.live_trading_enabled)
    if name in ("upstox", "zerodha"):
        raise NotImplementedError(f"{name} adapter is not implemented (see docs/BROKER_SETUP.md)")
    raise ValueError(f"unknown broker {name!r}")
