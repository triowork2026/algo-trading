import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (JSON, Boolean, DateTime, ForeignKey, Index, Integer, Numeric,
                        String, Text, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.session import Base

JsonType = JSON().with_variant(JSONB(), "postgresql")
Money = Numeric(18, 4)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _now()


class BrokerAccount(Base):
    __tablename__ = "broker_accounts"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    broker: Mapped[str] = mapped_column(String(32))
    client_id: Mapped[str] = mapped_column(String(64))  # verified account identity
    credentials_enc: Mapped[str | None] = mapped_column(Text)  # Fernet ciphertext
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    identity_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _now()
    __table_args__ = (UniqueConstraint("broker", "client_id"),)


class Instrument(Base):
    __tablename__ = "instruments"
    id: Mapped[uuid.UUID] = _uuid_pk()
    exchange: Mapped[str] = mapped_column(String(8))  # NSE | BSE
    symbol: Mapped[str] = mapped_column(String(64))
    broker_token: Mapped[str] = mapped_column(String(64))
    name: Mapped[str | None] = mapped_column(String(255))
    lot_size: Mapped[int] = mapped_column(Integer, default=1)
    tick_size: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("0.05"))
    __table_args__ = (UniqueConstraint("exchange", "symbol"),)


class WatchlistItem(Base):
    __tablename__ = "watchlist_items"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"))
    created_at: Mapped[datetime] = _now()
    __table_args__ = (UniqueConstraint("user_id", "instrument_id"),)


class LatestPrice(Base):
    """Last traded price per broker token, written by the market worker and read by the API (separate processes)."""
    __tablename__ = "latest_prices"
    broker_token: Mapped[str] = mapped_column(String(32), primary_key=True)
    price: Mapped[Decimal] = mapped_column(Money)
    price_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))   # exchange last-trade time (capped at receipt time)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MarketCandle(Base):
    __tablename__ = "market_candles"
    id: Mapped[uuid.UUID] = _uuid_pk()
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"))
    timeframe: Mapped[str] = mapped_column(String(4))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # candle open, UTC
    open: Mapped[Decimal] = mapped_column(Money)
    high: Mapped[Decimal] = mapped_column(Money)
    low: Mapped[Decimal] = mapped_column(Money)
    close: Mapped[Decimal] = mapped_column(Money)
    volume: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (UniqueConstraint("instrument_id", "timeframe", "ts"),
                      Index("ix_candles_lookup", "instrument_id", "timeframe", "ts"))


class Strategy(Base):
    __tablename__ = "strategies"
    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(128), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16))  # predefined | visual | python
    execution_mode: Mapped[str] = mapped_column(String(16), default="paper")  # paper|manual|auto
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("strategy_versions.id", use_alter=True, name="fk_strategy_current_version"))
    created_at: Mapped[datetime] = _now()
    versions: Mapped[list["StrategyVersion"]] = relationship(
        foreign_keys="StrategyVersion.strategy_id", back_populates="strategy")


class StrategyVersion(Base):
    """Immutable: enforced by a DB trigger in the migration."""
    __tablename__ = "strategy_versions"
    id: Mapped[uuid.UUID] = _uuid_pk()
    strategy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("strategies.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    config: Mapped[dict] = mapped_column(JsonType)  # normalized JSON config
    config_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()
    strategy: Mapped[Strategy] = relationship(foreign_keys=[strategy_id], back_populates="versions")
    __table_args__ = (UniqueConstraint("strategy_id", "version"),)


class StrategyRule(Base):
    __tablename__ = "strategy_rules"
    id: Mapped[uuid.UUID] = _uuid_pk()
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("strategy_versions.id"), index=True)
    section: Mapped[str] = mapped_column(String(8))  # entry | exit
    position: Mapped[int] = mapped_column(Integer)
    rule: Mapped[dict] = mapped_column(JsonType)


class StrategyPython(Base):
    __tablename__ = "strategy_python"
    id: Mapped[uuid.UUID] = _uuid_pk()
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("strategy_versions.id"), unique=True)
    source: Mapped[str] = mapped_column(Text)
    source_sha256: Mapped[str] = mapped_column(String(64))
    validated: Mapped[bool] = mapped_column(Boolean, default=False)


class TradeSignal(Base):
    __tablename__ = "trade_signals"
    id: Mapped[uuid.UUID] = _uuid_pk()
    strategy_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("strategy_versions.id"))
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"))
    side: Mapped[str] = mapped_column(String(4))
    reason: Mapped[dict] = mapped_column(JsonType)
    candle_refs: Mapped[dict] = mapped_column(JsonType)  # exact candles that produced it
    dedupe_key: Mapped[str] = mapped_column(String(128), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="new")
    created_at: Mapped[datetime] = _now()
    __table_args__ = (Index("ix_signals_created", "created_at"),)


class RiskSettings(Base):
    __tablename__ = "risk_settings"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), unique=True)
    max_capital: Mapped[Decimal] = mapped_column(Money, default=0)
    max_order_value: Mapped[Decimal] = mapped_column(Money, default=0)
    max_daily_loss: Mapped[Decimal] = mapped_column(Money, default=0)
    max_open_positions: Mapped[int] = mapped_column(Integer, default=0)
    max_quantity: Mapped[int] = mapped_column(Integer, default=0)
    max_exposure: Mapped[Decimal] = mapped_column(Money, default=0)
    stale_price_seconds: Mapped[int] = mapped_column(Integer, default=10)
    session_start: Mapped[str] = mapped_column(String(5), default="09:20")
    session_end: Mapped[str] = mapped_column(String(5), default="15:15")
    allowed_instruments: Mapped[list | None] = mapped_column(JsonType)
    kill_switch: Mapped[bool] = mapped_column(Boolean, default=False)
    # compliance gate (see docs/COMPLIANCE.md)
    compliance: Mapped[dict] = mapped_column(JsonType, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[uuid.UUID] = _uuid_pk()
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)
    broker_order_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    broker_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("broker_accounts.id"))
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"))
    signal_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("trade_signals.id"))
    side: Mapped[str] = mapped_column(String(4))
    order_type: Mapped[str] = mapped_column(String(8))
    quantity: Mapped[int] = mapped_column(Integer)
    filled_quantity: Mapped[int] = mapped_column(Integer, default=0)
    price: Mapped[Decimal | None] = mapped_column(Money)
    avg_fill_price: Mapped[Decimal | None] = mapped_column(Money)
    # PENDING -> SUBMITTED -> OPEN/PARTIAL/FILLED/REJECTED/CANCELLED/UNKNOWN(needs reconcile)
    status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    # Protective bracket (broker-resident stop-loss + target). protection: none|pending|active|target_hit|stop_hit|cancelled|unprotected
    stop_price: Mapped[Decimal | None] = mapped_column(Money)
    target_price: Mapped[Decimal | None] = mapped_column(Money)
    trail_jump: Mapped[Decimal | None] = mapped_column(Money)   # rupee step by which the broker trails the stop (None = fixed stop)
    protection: Mapped[str] = mapped_column(String(12), default="none", server_default="none", index=True)
    legs: Mapped[dict] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = _now()
    events: Mapped[list["OrderEvent"]] = relationship(back_populates="order")


class OrderEvent(Base):
    __tablename__ = "order_events"
    id: Mapped[uuid.UUID] = _uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = _now()
    order: Mapped[Order] = relationship(back_populates="events")


class Trade(Base):
    __tablename__ = "trades"
    id: Mapped[uuid.UUID] = _uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    broker_trade_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    side: Mapped[str] = mapped_column(String(4), default="BUY")
    quantity: Mapped[int] = mapped_column(Integer)
    price: Mapped[Decimal] = mapped_column(Money)
    fees: Mapped[Decimal] = mapped_column(Money, default=0)
    realized_pnl: Mapped[Decimal] = mapped_column(Money, default=0)
    price_estimated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))  # broker did not report the fill price
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Position(Base):
    __tablename__ = "positions"
    id: Mapped[uuid.UUID] = _uuid_pk()
    broker_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("broker_accounts.id"))
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    avg_price: Mapped[Decimal] = mapped_column(Money)
    realized_pnl: Mapped[Decimal] = mapped_column(Money, default=0)
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("broker_account_id", "instrument_id"),)


class BacktestRun(Base):
    __tablename__ = "backtest_runs"
    id: Mapped[uuid.UUID] = _uuid_pk()
    strategy_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("strategy_versions.id"))
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"))
    params: Mapped[dict] = mapped_column(JsonType)
    metrics: Mapped[dict | None] = mapped_column(JsonType)
    equity_curve: Mapped[list | None] = mapped_column(JsonType)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    created_at: Mapped[datetime] = _now()


class PaperTrade(Base):
    """Simulated only. Never joined to orders/trades."""
    __tablename__ = "paper_trades"
    id: Mapped[uuid.UUID] = _uuid_pk()
    strategy_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("strategy_versions.id"))
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[int] = mapped_column(Integer)
    entry_price: Mapped[Decimal] = mapped_column(Money)
    exit_price: Mapped[Decimal | None] = mapped_column(Money)
    pnl: Mapped[Decimal | None] = mapped_column(Money)
    status: Mapped[str] = mapped_column(String(8), default="open")
    opened_at: Mapped[datetime] = _now()
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExecutionLog(Base):
    __tablename__ = "execution_logs"
    id: Mapped[uuid.UUID] = _uuid_pk()
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id"), index=True)
    stage: Mapped[str] = mapped_column(String(32))  # compliance|risk|submit|reconcile
    outcome: Mapped[str] = mapped_column(String(16))
    detail: Mapped[dict] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = _now()


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64), index=True)
    detail: Mapped[dict] = mapped_column(JsonType, default=dict)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()


class SystemEvent(Base):
    __tablename__ = "system_events"
    id: Mapped[uuid.UUID] = _uuid_pk()
    component: Mapped[str] = mapped_column(String(32), index=True)
    level: Mapped[str] = mapped_column(String(8))
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
