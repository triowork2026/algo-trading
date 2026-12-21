# Broker Setup

Status: **no real broker adapter implemented yet.** Only the common interface and a mock adapter are planned first. A real adapter is written only against the broker's official documentation with real developer credentials; endpoints and auth flows are not guessed.

## Checklist before choosing (DhanHQ vs Upstox; Zerodha as alternative)
1. API access for this client's account type and written confirmation that self-hosted algo use is permitted.
2. Static IP whitelisting process (required by broker/regulation; not an authorization by itself).
3. Auth flow (OAuth/token expiry and daily re-login), sandbox availability, postback/webhook support.
4. Rate limits and order-rate thresholds; historical data and WebSocket quotas/pricing.
5. Algo identification / registration requirements.

## Credential handling
Entered via backend only, encrypted with `ENCRYPTION_KEY` (Fernet), never returned by the API, never logged. Passwords and OTPs are never stored.
