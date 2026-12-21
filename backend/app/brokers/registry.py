from app.brokers.base import BrokerAdapter
from app.brokers.mock.adapter import MockBroker
from app.core.config import Settings, get_settings


_MOCK: MockBroker | None = None
_SIMULATED: dict[str, MockBroker] = {}
SIMULATED = ("zerodha", "upstox")   # no real adapter: these names run on the built-in simulator


class _Simulated(MockBroker):
    """MockBroker under another broker's name. Never contacts that broker; all data is synthetic."""
    def __init__(self, name: str):
        super().__init__()
        self.name = name


def get_broker(name: str, settings: Settings | None = None) -> BrokerAdapter:
    global _MOCK
    s = settings or get_settings()
    if name == "mock":
        if _MOCK is None:  # shared so its in-memory orders/positions survive across requests
            _MOCK = MockBroker()
        return _MOCK
    if name == "dhan":
        from app.brokers.dhan.adapter import DhanBroker
        from app.brokers.dhan.tokens import resolve
        c = resolve("order", s)   # a renewed token (if any) takes the place of the .env one
        return DhanBroker(c.client_id, c.token, s.dhan_env,
                          allow_production=s.live_trading_enabled)
    if name in SIMULATED:
        if name not in _SIMULATED:
            _SIMULATED[name] = _Simulated(name)
        return _SIMULATED[name]
    raise ValueError(f"unknown broker {name!r}")
