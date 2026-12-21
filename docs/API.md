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

`execution_mode` accepts only `paper` or `manual`; `auto` is rejected until the compliance gate exists (Phase 5).

| GET/PUT | /risk/settings | limits; unset limits block new entries (fail-closed); `kill_switch` is read-only here |
| POST | /risk/kill-switch | `{enabled, confirm}`; ON pauses manual/auto strategies, never cancels exits; OFF needs `confirm:true`, nothing auto-resumes |
| POST | /backtesting/run | strategy, dates (≤30 days), capital, cost params → metrics, trades, equity curve; flagged `is_simulation`, `is_demo_data` |
| GET | /backtesting/runs, /backtesting/runs/{id} | saved results |
| GET | /paper-trading/summary, /paper-trading/trades | simulated only |

## Planned modules
/broker /market /instruments /strategies /strategy-builder /python-strategies /backtesting /paper-trading /signals /orders /positions /holdings /risk /reports /system. WebSockets: /ws/v1/{market,signals,orders,system}. List endpoints use `?page=&page_size=`. All order-placing endpoints go through compliance gate → risk engine; none accept raw broker calls.
