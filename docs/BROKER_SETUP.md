# Broker Setup

Chosen first broker: **DhanHQ**. The adapter (`backend/app/brokers/dhan/adapter.py`) was written from the official docs
(https://docs.dhanhq.co/api/v2/ and its machine-readable export), not from memory. Tests use fake HTTP only.
Upstox and Zerodha adapters are not implemented.

## What is implemented (REST)
| Capability | Dhan endpoint | Notes |
|---|---|---|
| authenticate | `GET /fundlimit` | validates token **and** checks `dhanClientId` equals the configured client (identity check) |
| funds | `GET /fundlimit` | `availabelBalance` (Dhan's spelling), `utilizedAmount` |
| instruments | compact scrip master CSV (`images.dhan.co/api-data/api-scrip-master.csv`) | columns verified from the real header; filtered to NSE series `EQ`, BSE groups `A`,`B` (adapter policy) |
| history | `POST /charts/intraday` (1,5,15,60 min), `POST /charts/historical` (daily) | needs a Dhan **Data API** subscription; intraday limited to 90 days per call (chunked); 3m/30m are derived from 1m |
| place / modify / cancel | `POST /orders`, `PUT /orders/{id}`, `DELETE /orders/{id}` | need whitelisted static IP in production; modify first reads the order (orderType + validity are required) |
| order book / status | `GET /orders`, `GET /orders/{id}` | status mapping below |
| positions / holdings | `GET /positions`, `GET /holdings` | |
Not implemented: live market WebSocket, order-update WebSocket / postback (reconciliation uses polling for now).

## Safety behaviour
- Sandbox by default (`https://sandbox.dhan.co/v2`). Production (`https://api.dhan.co/v2`) is refused unless `LIVE_TRADING_ENABLED=true` (and, from Phase 5, the compliance gate). Sandbox and production tokens are separate; never mix them.
- Token is sent only in the `access-token` header and is redacted from `repr`, errors and logs.
- **Idempotency:** Dhan has no idempotency key; `correlationId` (max 30 chars, `a-zA-Z0-9_-`) is the only client tag. Our 64-char idempotency key is normalized to its first 30 safe characters on place **and** on lookup. `find_order_by_tag()` scans the order book.
- **Timeouts:** place/modify/cancel that end in a timeout, network error, HTTP 5xx, unparseable 2xx or a response without `orderId` raise `BrokerTimeout` (outcome unknown). The execution engine must then call `find_order_by_tag()`; **never resubmit blindly**. HTTP 4xx (incl. rate limit) means not processed.
- Status mapping: TRANSIT/PENDING/MODIFIED/TRIGGERED → OPEN; PART_TRADED → PARTIAL; TRADED → FILLED; REJECTED; CANCELLED/EXPIRED → CANCELLED; anything else → UNKNOWN (reconciler must inspect).
- Documented limits to respect: orders 10/s and 7,000/day; data 5/s. The adapter enforces minimum request intervals.
- Static IP: required for place/modify/cancel and other write endpoints; one primary + one optional secondary; can't be changed again for 7 days; generate the access token after the IP is set. A static IP is a broker requirement, not an authorization (COMPLIANCE.md).
- Access tokens last 24 hours; renewal (`GET /RenewToken`) and API-key/consent flows exist but are **not** implemented yet. The client must supply a fresh token daily for now.

## ASSUMPTIONS to verify in the sandbox
1. Intraday `timestamp` is the candle **open** time (first 5m candle of a day should be 09:15 IST). The adapter fails loudly if timestamps look like a different epoch base. If it turns out to be close time, backtests/strategies would look ahead: check first.
2. `SEM_TICK_SIZE` is in paise (NSE equities show 5.0000 for a ₹0.05 tick).
3. `/profile` response fields are undocumented; only `/fundlimit` is used for identity.
4. The docs list two different order-status sets; the longer one is used.
5. Daily candle timestamps are anchored to 09:15 IST of the trading date.

## Smoke test (you run it; credentials stay on your machine)
1. Dhan Cloud (cloud.dhanhq.co): generate a **sandbox** access token.
2. In `backend/.env` set `BROKER=dhan`, `DHAN_ENV=sandbox`, `DHAN_CLIENT_ID=...`, `DHAN_ACCESS_TOKEN=...` (gitignored; never paste them in chat or commit them).
3. From `backend/`: `python -m scripts.dhan_sandbox_smoke` (read-only); add `--history RELIANCE` and/or `--place RELIANCE` (one 1-share sandbox order, then lookup by tag).
4. Send me only the printed output (it contains no secrets), especially the "first candle" line.

## Credential handling
Entered via environment only, never returned by the API, never logged. Passwords, PINs, TOTP secrets and OTPs are never stored.
