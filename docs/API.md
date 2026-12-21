# API

Base `/api/v1`; OpenAPI at `/docs` (disable or protect in production). Errors are JSON `{"detail": ...}`.

## Auth model
`POST /auth/login` sets an HttpOnly, SameSite=Strict `access_token` cookie and returns a `csrf_token`; send it as `X-CSRF-Token` on every non-GET request. Login is rate-limited (429).

## Implemented
| Method | Path | Notes |
|---|---|---|
| POST | /auth/login | 401 invalid, 429 rate limited |
| POST | /auth/logout | needs CSRF |
| GET | /auth/me | |
| GET | /system/health | public; db status, live_trading_enabled, demo_mode |

| POST | /strategy-builder/validate | normalized config → {valid, errors, timeframes} |
| GET/POST | /strategy-builder/predefined | list / build EMA crossover, RSI, MACD configs |
| GET/POST | /strategies | paginated list / create (config + optional python source) |
| GET | /strategies/{id} | current version config (+ source) |
| POST | /strategies/{id}/versions | new immutable version; strategy is deactivated until re-activated |
| POST | /strategies/{id}/activate, deactivate, pause, resume | re-validates before activation; audited |
| POST | /python-strategies/validate | static validation (AST) |
| POST | /python-strategies/test-run | sandbox run on SYNTHETIC demo candles; max 2 concurrent |
| GET | /broker/status | |

`execution_mode` is `paper`, `manual` or `auto`. Activating a manual/auto strategy is refused (409) when the compliance gate for the current broker target is unsatisfied, or when it has a stop-loss/target but either (a) only one of `stop_loss_pct`/`target_pct` is set (the broker bracket takes both) or (b) the broker environment cannot hold protective orders (Dhan sandbox). Paper strategies simulate stop/target and are never refused.

| GET/PUT | /risk/settings | limits; unset limits block new entries (fail-closed); `kill_switch` is read-only here |
| POST | /risk/kill-switch | `{enabled, confirm}`; ON pauses manual/auto strategies, never cancels exits; OFF needs `confirm:true`, nothing auto-resumes |
| POST | /backtesting/run | strategy, dates (≤30 days), capital, cost params → metrics, trades, equity curve; flagged `is_simulation`, `is_demo_data` |
| GET | /backtesting/runs, /backtesting/runs/{id} | saved results |
| GET | /paper-trading/summary, /paper-trading/trades | simulated only |

## Phase 5: live execution (every order path = idempotency → compliance gate → risk engine → broker)
| Method | Path | Notes |
|---|---|---|
| GET/PUT | /compliance | target (mock/sandbox/production), gate status for manual/auto, recorded attestations. Recording never grants permission |
| GET | /instruments, POST /instruments/sync | search / load from broker master |
| POST | /orders/preview | dry run of gate + risk, no side effects |
| POST | /orders | manual order; needs `client_key` (8-64 chars, idempotency) and `confirm:true`. Same key returns the same order; never sent twice. Optional `stop_price` + `target_price` (both or neither, BUY only) place a broker-side bracket: the entry becomes a marketable LIMIT, one leg cancels the other. Optional `trail_jump` (rupees, > 0, smaller than entry-to-target; needs the stop and target) makes the broker raise the stop by that step as the price rises. Order objects carry `protection` (`none/pending/active/target_hit/stop_hit/cancelled/unprotected`), `stop_price` (as placed), `current_stop` (as the broker holds it now), `trail_jump`, `target_price`, `legs`. Blocked with 409 `NO_BRACKET_SUPPORT` / `BAD_PROTECTION` / `NO_PRICE` before anything is sent |
| GET | /orders, /orders/{id} | list (`status`), detail with event log |
| POST | /orders/{id}/sync, /cancel | refresh from / cancel at broker |
| POST | /orders/{id}/resolve | operator decision for an UNKNOWN order (`not_placed` or `placed`+broker id), needs `confirm` |
| POST | /orders/reconcile | reconcile active orders and positions (broker wins) |
| POST | /orders/postback/{secret} | broker postback; 404 unless `POSTBACK_SECRET` set; payload untrusted, only triggers a re-fetch |
| GET | /signals, POST /signals/{id}/preview, approve, reject | manual approval; approve needs `confirm`, signals expire after `SIGNAL_MAX_AGE_S` |
| GET | /positions, POST /positions/{id}/exit | exit is a normal SELL through gate + risk (allowed under kill switch); it first cancels the position's protective legs and is **not sent** if that cannot be confirmed (409 `CANCEL_FAILED`/`CANCEL_UNCERTAIN`). Positions show `protection`, `stop_price`, `current_stop`, `trail_jump`, `target_price` |
| GET | /holdings, /trades | broker holdings (read-only); executions |

Errors: 409 `{stage, codes, message}` when blocked by gate/risk/sizing (no broker call made); 502 on broker errors. A broker timeout yields an order with status `UNKNOWN` (HTTP 201): the engine never resends; it looks the order up by its correlation tag, and otherwise an operator must resolve it.

## Phase 6: reports, monitoring, settings (all read-only, authenticated)
| Method | Path | Notes |
|---|---|---|
| GET | /reports/summary?from=&to= | fills, turnover, **gross** realized P&L, win rate, daily curve, per-instrument, order counts; max 366 days; `is_demo_data` when mock broker |
| GET | /reports/trades.csv, /reports/orders.csv | CSV export; cells starting with `= + - @` are neutralized against spreadsheet formula injection |
| GET | /system/status | db, target, kill switch, worker heartbeats (stale after 120 s), active/UNKNOWN orders, price-feed freshness, 24h warnings, `alerts[]` |
| GET | /system/events | warnings/errors (heartbeats excluded) |
| GET | /audit-logs?action= | paginated audit trail |
| GET | /settings | effective config; credentials shown only as configured/not set |

## Market Watch
| Method | Path | Notes |
|---|---|---|
| GET | /market/watchlist | your watchlist: last price, age, `stale` (older than your stale-price limit), today's open/high/low from stored 1-minute candles, change since that open (not the previous close). Missing data is `null`, never invented |
| POST | /market/watchlist | `{exchange, symbol}`; 404 unknown instrument, 409 duplicate or >50 items |
| DELETE | /market/watchlist/{exchange}/{symbol} | |
Watchlist symbols are streamed by the market worker automatically.

## Broker connection
`GET /broker/connection` (configuration view, no secrets), `POST /broker/test` (read-only: authenticate, identity, funds).

## Planned modules
/broker /market /instruments /strategies /strategy-builder /python-strategies /backtesting /paper-trading /signals /orders /positions /holdings /risk /reports /system. WebSockets: /ws/v1/{market,signals,orders,system}. List endpoints use `?page=&page_size=`. All order-placing endpoints go through compliance gate → risk engine; none accept raw broker calls.
