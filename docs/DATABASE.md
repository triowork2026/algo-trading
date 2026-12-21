# Database

PostgreSQL 16. SQLAlchemy models in `backend/app/models/__init__.py`; migrations in `backend/migrations/` (Alembic). UUID primary keys, UTC `timestamptz`, `NUMERIC(18,4)` money, JSONB for flexible config.

## Relationships
```
users 1─* broker_accounts 1─* orders 1─* order_events
users 1─1 risk_settings                orders 1─* trades
strategies 1─* strategy_versions (immutable)
strategy_versions 1─* strategy_rules | 1─1 strategy_python
strategy_versions 1─* trade_signals ─(optional)─* orders
strategy_versions 1─* backtest_runs | paper_trades
instruments 1─* market_candles | orders | positions | trade_signals | paper_trades
orders 1─* execution_logs
audit_logs, system_events: append-only, loosely coupled
```

## Integrity rules
- `strategy_versions` is immutable: a DB trigger rejects UPDATE/DELETE (tested). A change = new version row; `strategies.current_version_id` points at the live one.
- `orders.idempotency_key` UNIQUE and `orders.broker_order_id` UNIQUE: a duplicate submission cannot create a second row.
- `trade_signals.dedupe_key` UNIQUE: same strategy version + instrument + candle produces one signal.
- `market_candles` UNIQUE(instrument, timeframe, ts): no duplicate candles.
- `paper_trades` has no FK to `orders`/`trades`; live and paper data never share rows.
- Order states: PENDING → SUBMITTED → OPEN/PARTIAL/FILLED/REJECTED/CANCELLED; UNKNOWN = timeout, must be reconciled against broker order book.

## Indexing
Candles `(instrument_id, timeframe, ts)`; orders `status`; order_events/trades/execution_logs by `order_id`; signals `created_at`; audit_logs `action`; system_events `component`. Revisit with `EXPLAIN` once real volumes exist; consider monthly partitioning of `market_candles` if 1m history grows large.

## Commands
`alembic upgrade head` · `alembic revision --autogenerate -m msg` (review the output; triggers are hand-written).
