# Compliance & Regulatory Notes

> Engineering notes, **not legal advice**. Verify against current SEBI circulars, exchange circulars and broker terms before any live use. Nothing here asserts exchange or SEBI approval of this software.

## Blockers before live automatic trading
1. Written confirmation from the chosen broker that this client may run self-hosted API algo trading (eligibility, API terms, whether algo registration/identification is required).
2. Static IP whitelisting is a broker requirement, **not** an authorization. It does not by itself permit self-hosting.
3. Applicability of SEBI's retail algo framework (algo identification/registration, order-rate thresholds, vendor-algo rules) must be confirmed with the broker. Python strategies supplied by a developer may be treated as vendor/third-party algos; visual configuration does not change that.
4. Audit-log retention period to be confirmed and configured.

## In-app compliance gate
`compliance_gate` settings (DB, audited): broker_written_confirmation (bool + reference + date), static_ip_registered, algo_registration_status, operator acknowledgement. Auto execution refuses to start unless all required fields are set **and** `LIVE_TRADING_ENABLED=true`. Manual live orders also require the gate (configurable).

## Not done / unknown
Exact thresholds and dates must be looked up from official sources by the client's compliance contact; they are intentionally not hardcoded here.


## Phase 5 gate (implemented)
Mock and sandbox targets are not gated (no real money). Production requires `LIVE_TRADING_ENABLED=true`, a recorded static IP registration and operator acknowledgement; automatic orders additionally need a recorded written broker confirmation (with reference) and an algo registration status of `not_required` or `registered`. These are the client's own attestations; the app does not verify them and nothing here is regulatory advice or approval. Confirm requirements with your broker.
