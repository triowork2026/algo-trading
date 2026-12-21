from app.brokers.base import BrokerAdapter
from app.brokers.mock.adapter import MockBroker


def get_broker(name: str) -> BrokerAdapter:
    if name == "mock":
        return MockBroker()
    if name in ("dhan", "upstox", "zerodha"):
        raise NotImplementedError(
            f"{name} adapter not implemented: requires official docs and credentials (docs/BROKER_SETUP.md)")
    raise ValueError(f"unknown broker {name!r}")
