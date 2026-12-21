from app.brokers.base import BrokerAdapter


class SubscriptionManager:
    """Reference-counted subscriptions: several consumers (watchlist, strategies) may share a token."""

    def __init__(self, broker: BrokerAdapter, max_subscriptions: int = 200):
        self.broker, self.max = broker, max_subscriptions
        self._refs: dict[str, set[str]] = {}

    @property
    def tokens(self) -> set[str]:
        return set(self._refs)

    async def subscribe(self, consumer: str, tokens: list[str]) -> None:
        new = [t for t in tokens if t not in self._refs]
        if len(self._refs) + len(new) > self.max:
            raise ValueError(f"subscription limit {self.max} exceeded")
        for t in tokens:
            self._refs.setdefault(t, set()).add(consumer)
        if new:
            await self.broker.subscribe_instruments(new)

    async def unsubscribe(self, consumer: str, tokens: list[str]) -> None:
        gone = []
        for t in tokens:
            refs = self._refs.get(t)
            if refs is None:
                continue
            refs.discard(consumer)
            if not refs:
                del self._refs[t]
                gone.append(t)
        if gone:
            await self.broker.unsubscribe_instruments(gone)

    async def resubscribe_all(self) -> None:
        """After a reconnect."""
        if self._refs:
            await self.broker.subscribe_instruments(list(self._refs))
