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
Order-update WebSocket: see "Dhan order-update stream" below. Not implemented: postbacks.

## Safety behaviour
- Sandbox by default (`https://sandbox.dhan.co/v2`). Production (`https://api.dhan.co/v2`) is refused unless `LIVE_TRADING_ENABLED=true` (and, from Phase 5, the compliance gate). Sandbox and production tokens are separate; never mix them.
- Token is sent only in the `access-token` header and is redacted from `repr`, errors and logs.
- **Idempotency:** Dhan has no idempotency key; `correlationId` (docs say max 30 chars; the sandbox enforces 25; `a-zA-Z0-9_-`) is the only client tag. Our 64-char idempotency key is normalized to its first 25 safe characters on place **and** on lookup. `find_order_by_tag()` scans the order book.
- **Timeouts:** place/modify/cancel that end in a timeout, network error, HTTP 5xx, unparseable 2xx or a response without `orderId` raise `BrokerTimeout` (outcome unknown). The execution engine must then call `find_order_by_tag()`; **never resubmit blindly**. HTTP 4xx (incl. rate limit) means not processed.
- Status mapping: TRANSIT/PENDING/MODIFIED/TRIGGERED → OPEN; PART_TRADED → PARTIAL; TRADED → FILLED; REJECTED; CANCELLED/EXPIRED → CANCELLED; anything else → UNKNOWN (reconciler must inspect).
- Documented limits to respect: orders 10/s and 7,000/day; data 5/s. The adapter enforces minimum request intervals.
- Static IP: required for place/modify/cancel and other write endpoints; one primary + one optional secondary; can't be changed again for 7 days; generate the access token after the IP is set. A static IP is a broker requirement, not an authorization (COMPLIANCE.md).
- Access tokens last 24 hours; renewal (`GET /RenewToken`) and API-key/consent flows exist but are **not** implemented yet. The client must supply a fresh token daily for now.

## Verified against the Dhan sandbox (2026-12-21)
- Auth + identity check work; sandbox account starts with ₹10,00,000 play money.
- Instrument master lookup works (NSE:RELIANCE → securityId 2885; tick ₹0.10 confirms the paise assumption).
- Order placement works (MARKET, CNC, NSE_EQ); orders stay `PENDING`/OPEN, nothing fills in the sandbox.
- **correlationId limit is 25 characters in the sandbox, not the documented 30** (26+ fails with DH-905 "input error"). The adapter uses 25.
- **Sandbox order book `GET /orders` and `GET /orders/external/{id}` return empty/404 even for existing orders**; `GET /orders/{id}` works (returns a one-element list; handled). So tag-based reconciliation cannot be tested on the sandbox and its production behaviour is unknown. **Rule for the execution engine:** `find_order_by_tag() == None` means "not seen", never "not placed". After a timeout with no match the order stays UNKNOWN (manual review / extra evidence such as positions or trade book) — no automatic resubmission.
- Sandbox history returns a small canned dataset (Feb 2025, prices unrelated to the real market) that ignores the requested dates and interval. Timestamps are standard Unix epoch and the first candle of each day is 09:15 IST, which is consistent with `timestamp` = candle OPEN time, but this is not conclusive because the data is canned. Confirm once with real (production, read-only) data before trusting backtests.

## ASSUMPTIONS still to verify
1. Intraday `timestamp` is the candle **open** time (see above: consistent, not conclusive). The adapter fails loudly if timestamps fall outside the requested range. If it turns out to be close time, backtests/strategies would look ahead.
2. (Confirmed for RELIANCE) `SEM_TICK_SIZE` is in paise.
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


## Simulated brokers: mock, zerodha, upstox
`BROKER=mock` (default), `BROKER=zerodha` and `BROKER=upstox` all run on the **built-in simulator**: synthetic prices and instruments (DEMOA/DEMOB/DEMOC), orders that fill instantly, failure hooks for timeout drills. **No connection is made to Zerodha or Upstox and no credentials are read for them**; the names exist so the whole application can be set up and exercised as if for those brokers. They are never treated as production (not gated, never touch real money), and the UI labels the data as demo. Real adapters for them are not built.

## Dhan live market feed (read-only)
Implemented from the official Live Market Feed page: `wss://api-feed.dhan.co`, Quote subscription (RequestCode 17), little-endian binary packets, ≤100 instruments per message, 5000 per connection.
- Needs a token **with the Data API plan** (the sandbox has no feed, so this uses a production token). Put it in `DHAN_FEED_CLIENT_ID` / `DHAN_FEED_ACCESS_TOKEN` in the server `.env` only. Dhan tokens are not scoped to data; treat it as a trading secret and never paste it in chat or logs (the feed code never logs the URL that carries it and never calls an order endpoint). Order credentials stay separate (sandbox by default).
- `market-worker` streams `FEED_SYMBOLS` + the risk allow-list + open positions (re-evaluated every 30 s), writes the latest price per token to `latest_prices` (the API reads it for stale-price protection), stores completed candles, and reports a heartbeat. Without credentials it idles and System Monitoring says so.
- Price age is measured from the exchange's last-trade time. Ticks stamped >10 min in the future are dropped (counted in the heartbeat). A token listed on both NSE and BSE streams the NSE one only.
- Auth failures (806-810) back off 2 minutes instead of hammering the server (code 805 warns of blocking).
- **Not yet verified with live data** (no Data API plan was available): the epoch convention of last-trade time, and whether one WebSocket message can carry several packets (the parser handles both). Run it against the real feed outside market hours and during a session before trusting prices for live orders.
- Not implemented: market depth, index/F&O packets.

## Protective orders on Dhan (Super Orders) - UNVERIFIED
Built from the Super Order pages (`POST /super/orders`, `GET /super/orders`, `DELETE /super/orders/{id}/{leg}`). **They are not in Dhan's sandbox endpoint list**, so the adapter refuses them there (`supports_brackets` is false) and the app refuses to activate/send protected orders in that environment. Assumptions to verify with a 1-share production order: `trailingJump: 0` means no trailing (the docs list the field as required); an entry-leg status of `CLOSED` after a leg executes (treated as filled only when fully filled, otherwise `UNKNOWN`); leg statuses map PENDING/TRANSIT/MODIFIED/TRIGGERED to open and TRADED to filled; the leg details contain no fill price, so leg exits are recorded at the leg's level with `price_estimated`. Order placement needs the whitelisted static IP like every order API.

## Dhan order-update stream (production only) - UNVERIFIED
Built from the Live Order Update page: `wss://api-order-update.dhan.co`, login message `{"LoginReq":{"MsgCode":42,"ClientId":..,"Token":..},"UserType":"SELF"}` (the token travels in that message, never in the URL, and is never logged), updates as `{"Type":"order_alert","Data":{...}}`. It is **not documented for the sandbox**, so it runs only when `BROKER=dhan`, `DHAN_ENV=production`, `LIVE_TRADING_ENABLED=true` and the order credentials are set; otherwise `execution-worker` reports `order_stream: disabled...` and nothing connects.

- **A push is only a hint.** Nothing in it is written to the database. The worker uses it to decide *which* order to re-fetch from the REST API (matched by broker order id, algo order id, or the correlation id derived from our idempotency key; bracket-leg updates re-check that instrument's protected orders). Forged or garbled messages therefore cannot change state. IDs are format-checked and messages over 64 KB are dropped.
- UNKNOWN orders are still recovered only by the tag lookup; an id from a push is never adopted.
- Terminal updates (TRADED/CANCELLED/REJECTED/EXPIRED) and updates for orders we do not know (placed in the broker app) also trigger a position reconcile.
- The 30 s polling reconcile keeps running as the safety net. After every (re)connect a full reconcile runs to cover what was missed. Reconnects back off 1 s up to 60 s (2 min after an auth failure).
- System Monitoring alerts "Order update stream disconnected (30 s polling continues)" when the `order_stream` heartbeat is stale or not `connected`.
- To verify: with a 1-share production order, confirm the field names (`OrderNo`, `AlgoOrdNo`, `CorrelationId`, `SecurityId`, `Status`, `LegNo`, `Remarks`) and that fills show up in Orders within about a second.

## Access-token lifecycle (renewal) - UNVERIFIED against a live account
Dhan access tokens are valid for **24 hours**. Built from the official authentication docs:
- **Renew** (automatic): `GET https://api.dhan.co/v2/RenewToken` with headers `access-token` + `dhanClientId` returns a new token for another 24 h. It works **only while the current token is still valid**. `execution-worker` checks every 10 minutes and renews any token with less than `TOKEN_RENEW_BEFORE_HOURS` (default 6) left. Order token: production Dhan only. Feed token (`DHAN_FEED_*`): whenever set.
- **Where renewed tokens live**: `TOKEN_STORE_DIR` (docker volume `tokens`, 0600 files, encrypted with `ENCRYPTION_KEY`, which production requires). The API, market worker and execution worker all read from there; the market feed and order stream pick the new token up on their next (re)connect. `.env` is never rewritten. If you later put a different token in `.env`, that one wins.
- **Expired token** (host was down >24 h, or renewal kept failing): it cannot be renewed. Generate a new one at web.dhan.co, then run on the server `docker compose exec execution-worker python -m app.tools.set_token order` (or `feed`) and paste it at the hidden prompt. It is checked against `GET /v2/profile`, then stored. Never pass a token as a command-line argument.
- **Not implemented, on purpose**: generating tokens from PIN + TOTP (`auth.dhan.co/app/generateAccessToken`) would require the app to hold your Dhan PIN and TOTP secret; the API-key/secret consent flow needs a browser login. Say so if you want either.
- Visible in **Broker Connection** (time left, "Renew order token now" button; the token is never shown) and **System Monitoring** (alert at <6 h left, top alert when expired).
- To verify: confirm renewal returns `accessToken`/`expiryTime`, whether the old token stops working immediately (the feed and stream then reconnect with the new one), and that the 401 on an expired token matches `DH-901`.

## Trailing stop on Dhan (Super Order `trailingJump`) - UNVERIFIED
A strategy with `trailing_stop_pct` sends `trailingJump` = that percent of the entry reference price as a rupee amount (rounded down to the tick, minimum one tick) with the Super Order; without it the adapter sends `0` (no trailing). The docs describe the field as the "price jump by which stop loss should be trailed" and the modify call says "set to 0 to cancel trailing"; they do not spell out the exact trailing algorithm. The app and the simulator assume the stepped rule in `execution/trailing.py` (stop rises by one jump for every jump the price rises above the entry/last step). **Verify with a 1-share production order before relying on it:** that the stop leg's `triggerPrice` in `GET /super/orders` rises as expected, that the stop fills at roughly the raised level, and that `trailingJump` is accepted for your instrument's tick size. The jump must be positive and smaller than the entry-to-target distance (checked before anything is sent).
