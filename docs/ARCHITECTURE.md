# Architecture

## Overview
Single-client NSE/BSE equity algo platform. Modular monolith (FastAPI) + Celery workers, PostgreSQL, Redis, React SPA behind Nginx.

```
React SPA ──HTTPS──> Nginx ──> FastAPI (REST /api/v1, WS /ws/v1)
                                   │
        ┌──────────────┬───────────┼───────────────┬──────────────┐
   market-worker   strategy-worker │         execution-worker     │
   (broker WS →    (candles →      │         (signal → risk →     │
    candles)        signals)       │          broker order)       │
        └──────── Redis (pub/sub, queues, cache) ────────────────┘
                                   │
                              PostgreSQL
```

## Layering rules
- `brokers/` — only place that talks to a broker. Common `BrokerAdapter` ABC; `mock/` for dev (can never route to a real endpoint); one real adapter chosen after official docs/credentials exist.
- `strategies/` — pure: candles in, `Signal` out. No broker, DB or order access. Python strategies run in a separate sandboxed subprocess (rlimits, no network, AST allowlist), never `exec()` in the API process.
- `risk/` — independent of strategies. Every order intent (manual, auto, paper-to-live never) passes `RiskEngine.validate()`; enforced server-side.
- `execution/` — the only path to `place_order`. Order: compliance gate → authorization → risk → idempotency key → persist `PENDING` → submit. On timeout: **never retry**; query broker order book by idempotency tag/ref first. Submission success ≠ fill; state moves only via postback/reconciliation.
- `paper_trading/` — separate tables (`paper_trades`) and a simulated broker; no import path to live adapters.
- `market_data/` — candle aggregation (Asia/Kolkata sessions, UTC storage), unique (instrument, timeframe, ts), only closed candles feed strategies (no look-ahead), stale-feed detection.

## Safety gates (all must pass for live orders)
1. `LIVE_TRADING_ENABLED=false` by default (env).
2. Compliance gate record: written broker confirmation + eligibility flags, set by the client in DB, audited.
3. Verified broker account identity matches configured account.
4. Kill switch off, risk checks pass, market feed healthy.

## Auth
Single user seeded via CLI (no registration). Argon2 hashes, short-lived JWT in HttpOnly SameSite cookie, CSRF header for mutating calls, login rate limiting. Broker credentials Fernet-encrypted at rest; tokens never logged.

## Key decisions
- Custom event-driven backtester (avoids Backtrader's maintenance/dependency issues); pandas/numpy indicators implemented in-house to avoid TA-Lib native build in Docker (pandas-ta optional).
- Python 3.12 in containers (dev venv may be newer).

## Phase 2 status (implemented)
- `brokers/base.py` adapter ABC + `BrokerTimeout` (outcome unknown → caller must check order book, never blind-retry). `brokers/mock/` is in-memory, synthetic, `is_mock=True`, with failure hooks (`timeout_accepted`, `timeout_lost`, `reject`) for reconciliation tests. `registry.get_broker()` raises for dhan/upstox/zerodha until real adapters exist.
- `market_data/`: `sessions.py` (IST, injected holidays), `candles.py` (aligned buckets, complete-only emission, late/duplicate/off-session drops, no gap fabrication, `resample` with `as_of` for no look-ahead), `feed_monitor.py` (stale tick + heartbeat), `subscriptions.py` (ref-counted), `service.py` (stream→monitor→aggregator, reconnect with backoff), `store.py` (idempotent complete-candle persistence).
- Not yet: real broker adapter, instrument master sync job, historical backfill job, WebSocket fan-out to the UI, depth handling.

## Phase 3 status (implemented)
- `strategies/indicators.py` (EMA SMA-seeded, Wilder RSI, MACD 12/26/9; warm-up = NaN), `schema.py` (strict normalized JSON; the only thing the visual builder emits), `evaluator.py` (complete candles only, per-operand timeframe, crossings need same-timeframe operands, human-readable reasons + exact candle refs), `predefined.py`, `signals.py` (dedupe key = version+instrument+action+trigger candle).
- Python strategies: `pysandbox/validator.py` (AST allowlist: single `TradingStrategy.generate_signal(self, market_data)`, no imports/dunders/introspection builtins/generators/decorators) and `runner.py` + `worker.py` (separate `python -I` subprocess, empty env, temp cwd, wall timeout, RLIMIT CPU/AS/FSIZE/NOFILE/NPROC, private network namespace via `unshare` where the host permits, result reported as `network_isolated`). Output is only BUY/SELL/HOLD and becomes the same `SignalResult` as visual strategies.
- **Sandbox honesty:** a Python-level sandbox is not a hard security boundary. Treat the AST checks + rlimits as defence in depth; production hosts should additionally run workers in a container with no network, read-only filesystem and a seccomp profile. Only the client's own code should ever be run.
- Strategy service: immutable versions (new version deactivates the strategy), activation re-validates, every change audited. UI: Strategies, Strategy Builder (rule editor), Python Editor.
- Not yet: backtest from the builder, strategy execution loop (candles → evaluate → signal → risk), per-instrument universe checks against the instrument master.

## Phase 4 status (implemented)
- **Risk engine** (`risk/engine.py`, pure, independent of strategies): fail-closed when limits are unset; entry checks = kill switch, session (IST), instrument allow-list, stale price, qty/order value/capital/exposure/open positions/daily loss, duplicate (idempotency key + identical order within a window), broker health (live only). Exits that reduce a long skip entry limits (never trap the client) but still check short-sell, duplicate, session. Limits live in `risk_settings`; kill switch audited and pauses manual/auto strategies.
- **Backtester** (`backtesting/`): fills at the NEXT candle open, adverse slippage, full cost model (illustrative defaults, must be set from the broker contract note), stop-before-target on same-candle ties, gap fills at open, causal indicators via a cursor (tested equal to prefix-only evaluation). Visual/predefined strategies only. Results saved in `backtest_runs`, flagged simulation / demo data.
- **Paper trading** (`paper_trading/`): simulated account + `PaperTrader` (signal → risk engine → simulated fill, SL/target on ticks); writes only `paper_trades`; a test asserts no broker imports.
- **Strategy runner** (`strategies/runner.py`): complete candle → evaluate active strategies → deduped signal → paper trade; manual-mode signals stay `new` for approval (Phase 5).
- UI: Backtesting, Paper Trading, Risk Management (kill switch with confirmations).
- Not yet: a worker process wiring MarketDataService + StrategyRunner (needs real feed/history), historical warm-up from a real broker, live-risk context from real positions (Phase 5), Python-strategy backtests, background (Celery) backtests.


## Phase 5: execution engine (`backend/app/execution`)
- `ExecutionService.submit`: idempotency key → compliance gate → broker identity check → risk validation → persist PENDING (committed before the broker call) → place. A timeout marks the order `UNKNOWN` and is recovered by looking the order up by tag; it is **never resent**. Dhan sandbox's order book is empty, so "not found" means "not seen", not "not placed": UNKNOWN orders need operator review.
- Fills become `Trade` rows and update `Position`; `reconcile_orders` and `reconcile_positions` (broker wins, discrepancies audited). `app/workers/execution_loop.py` runs both every 30 s (docker `execution-worker`).
- Manual strategies produce signals the client approves in the UI; `auto` strategies go through `AutoExecutor` with the stricter gate (broker written confirmation + algo status).
- Prices: `execution/prices.py`. The market worker writes `latest_prices` (Postgres); the API reads the freshest of the in-process demo store and that table. No feed credentials means no prices, so real-broker orders are blocked as STALE_PRICE.
- **Protective orders** (`execution/protection.py`, `ExecutionService._apply_legs`): a BUY with `stop_price`+`target_price` is placed as one broker *bracket* (Dhan Super Order: entry + target leg + stop-loss leg, one-cancels-other) so protection survives our workers being down. Entry is a marketable LIMIT (last price + `BRACKET_ENTRY_BUFFER_PCT`, default 0.3%). `Order.protection` tracks the state; leg executions become SELL trades and reduce the position. Brokers without the capability (Dhan sandbox) refuse protected orders rather than run unprotected.
  - Any SELL for that instrument first cancels the live legs (so a leg can never sell the same shares again); if that cannot be confirmed the SELL is not sent. If the SELL then fails, the position is flagged **UNPROTECTED** (System Monitoring alert, Positions/Orders banners). Legs cancelled outside the app are detected on reconcile and flagged the same way.
  - Dhan's super-order leg details carry no fill price, so leg SELL trades are recorded at the leg level and marked `price_estimated`; the broker position reconciliation remains the truth for quantity.
- Trailing stop (`trailing_stop_pct`, needs `stop_loss_pct`; live also needs a target): a *stepped* trail defined once in `execution/trailing.py` and used identically by backtests, paper trading, the simulator and (via Super Order `trailingJump`) Dhan. The stop starts at the stop-loss; each time the price makes a new high one *jump* (= trailing_stop_pct of the entry price, rounded to the tick, at least one tick) above the reference, the stop and reference rise by one jump; the stop never falls. Backtests raise the stop from a candle's high only for the NEXT candle (no look-ahead). Live, the broker trails the stop; the app records the broker's current stop (`legs.STOP_LOSS_LEG.trigger`, shown as `current_stop`) and keeps the originally placed one in `stop_price`.
- Manual orders (Live Trading form / `POST /orders`) can carry `trail_jump` (rupees) together with a stop and target; strategies use `trailing_stop_pct` instead.
- Not implemented: persisting paper trailing progress across a worker restart (the stop is re-derived and re-trails), protection for partially filled entries sized differently from the legs, and re-attaching legs to an existing position.
- Tokens: Dhan access tokens (24 h) are renewed by `execution-worker` (`app/workers/token_renewal.py`, `app/brokers/dhan/tokens.py`); renewed tokens are stored encrypted in a shared volume and read by every process on (re)connect. Expired tokens need an operator (`app.tools.set_token`).
- Order updates: the Dhan order-update WebSocket (production only) is consumed by `execution-worker` as a *hint* source: a push selects which order to re-fetch via REST, and is never written to the database. The 30 s polling reconcile remains the safety net, and a full reconcile runs after every reconnect.

## Phase 6: operations
- Reports are computed from this app's `trades`/`orders` (broker-reported fills). P&L is gross of brokerage, charges and taxes and is labelled as such; it is not a contract note or tax document.
- Workers write a heartbeat (`services/heartbeat.py`, one row per worker updated in place). `/system/status` turns stale or missing heartbeats, UNKNOWN orders and an active kill switch into explicit alerts instead of reporting green.
- Settings are read-only in the UI; secrets live only in the server `.env`.
- Not yet: market-data and strategy workers do not report heartbeats (they are not wired yet); email/Telegram alerting; scheduled report generation.

## Market data worker (`app/workers/market_loop.py`)
Dhan feed (`brokers/dhan/feed.py`, parser + reconnecting stream) -> `MarketDataService` (candle aggregation, reconnect/backoff) -> `latest_prices` + `market_candles`. 

## Strategy worker (`app/workers/strategy_loop.py`)
Polls `market_candles` (complete candles only) and `latest_prices`; feeds `StrategyRunner`; re-reads active strategies every ~10 s (activation, pause, new versions) and the risk settings every cycle (`expire_all`, because the session is long-lived: the kill switch set by the API is seen within 2 s).
- **paper**: simulated fills via the risk engine; open paper positions are rebuilt from `paper_trades` after a restart (stop/target re-derived, cash derived: entry costs are not persisted, so it can differ slightly).
- **manual**: signal stored as `new` for approval on Live Trading. **auto**: `AutoExecutor` -> `ExecutionService` (gate, risk, idempotent submit; the signal's dedupe key is the order key, so a re-run cannot double-send).
- Candles older than `SIGNAL_MAX_AGE_S` only warm indicators: no catch-up trading after downtime. Python strategies are not run by the worker (they are validated/tested in the sandbox only).
- Each strategy trades the instrument in its own config; the market worker streams active strategies' instruments automatically (re-evaluated every 30 s).
- System status alerts when strategies are active but the worker is missing or stale.
