from app.brokers.base import BrokerAdapter
from app.brokers.mock.adapter import MockBroker
from app.core.config import Settings, get_settings


_MOCK: MockBroker | None = None


def get_broker(name: str, settings: Settings | None = None) -> BrokerAdapter:
    global _MOCK
    s = settings or get_settings()
    if name == "mock":
        if _MOCK is None:  # shared so its in-memory orders/positions survive across requests
            _MOCK = MockBroker()
        return _MOCK
    if name == "dhan":
        from app.brokers.dhan.adapter import DhanBroker
        return DhanBroker(s.dhan_client_id, s.dhan_access_token, s.dhan_env,
                          allow_production=s.live_trading_enabled)
    if name in ("upstox", "zerodha"):
        raise NotImplementedError(f"{name} adapter is not implemented (see docs/BROKER_SETUP.md)")
    raise ValueError(f"unknown broker {name!r}")
