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

## Planned modules
/broker /market /instruments /strategies /strategy-builder /python-strategies /backtesting /paper-trading /signals /orders /positions /holdings /risk /reports /system. WebSockets: /ws/v1/{market,signals,orders,system}. List endpoints use `?page=&page_size=`. All order-placing endpoints go through compliance gate → risk engine; none accept raw broker calls.
