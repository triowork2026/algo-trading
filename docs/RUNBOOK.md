# Operations runbook

For the single operator. Nothing here is legal or regulatory advice; confirm broker and exchange requirements with your broker.

## Daily
1. Open **System Monitoring**: no alerts, execution worker healthy, no UNKNOWN orders.
2. Before the session: check the broker token is valid (Dhan access tokens expire; see BROKER_SETUP.md) and the kill switch is off only if you intend to trade.
3. After the session: **Orders** → *Reconcile with broker*; **Positions** should match the broker's own screen.

## Incidents
| Situation | Action |
|---|---|
| Order shows **UNKNOWN** | The broker did not confirm. The app never resends. Open the broker's own order screen. Not there → *Resolve → never placed*. There → *Resolve → exists* and enter the broker order id. Never guess. |
| **UNPROTECTED** position alert | The stop-loss/target legs are gone (cancelled in the broker app, rejected, or an exit failed after they were cancelled). Open the broker app now: place a stop yourself or exit (Positions → Exit). Then check the order's event log. |
| Something looks wrong / runaway strategy | **Risk → Activate kill switch**. It blocks new entries and pauses manual/auto strategies. It does not cancel orders or close positions: do that deliberately (Orders → Cancel, Positions → Exit). |
| Execution worker alert (stale heartbeat) | `docker compose logs --tail=100 execution-worker`; `docker compose restart execution-worker`. Run *Reconcile with broker* afterwards. |
| **Order update stream disconnected** alert | Live fills are now picked up by the 30 s polling only (a delay, not data loss). Check `docker compose logs --tail=100 execution-worker`; an auth-style failure means the token expired (see *Token expired*). It reconnects by itself and reconciles on reconnect. |
| Broker errors 502 | Check broker status and token. Existing orders stay as they are; reconcile when the broker is back. |
| Token expiring / expired | Tokens last 24 h and are renewed automatically while still valid (Broker Connection shows time left; *Renew order token now* forces it). If already **expired** it cannot be renewed: generate a new one at web.dhan.co, then `docker compose exec execution-worker python -m app.tools.set_token order` (or `feed`) and paste it at the hidden prompt. Never paste tokens into chat, tickets, logs or command arguments. |
| Suspected leaked token/secret | Revoke at the broker first, then rotate `.env`, restart, and review **Audit log**. |
| Database damage | Stop app (`docker compose stop backend execution-worker`), `deployment/scripts/restore.sh`, then reconcile orders/positions: the broker is the source of truth. |

## Backups
Cron: `30 18 * * * /opt/algotrade/deployment/scripts/backup.sh`. Copy `backups/` off the server. Do a test restore on a scratch host at least once before going live and after any schema change.

## Go-live checklist (production money). All must be true.
- [ ] Paper trading and Dhan **sandbox** runs behaved correctly for an agreed period, including a deliberate timeout/UNKNOWN drill.
- [ ] Broker confirmed in writing what is permitted for API trading on your account (static IP requirement, algo/API rules, auto vs manual).
- [ ] Static IP registered with the broker and recorded under Risk → compliance checklist; operator acknowledgement recorded.
- [ ] For automatic strategies: written broker confirmation reference recorded, algo registration status set.
- [ ] Every risk limit set (the engine blocks entries while any is unset); limits are small for the first live days.
- [ ] The Dhan live feed is configured (`DHAN_FEED_*`, Data API plan) and has been **verified against real data** (timestamps, prices vs the broker app, System Monitoring shows the market worker streaming). The parser is written from the docs but unverified with live data.
- [ ] Protective stop/target orders (Dhan Super Orders) are **unverified against Dhan** (not in the sandbox): place one 1-share protected order in production, confirm both legs appear in the Dhan app, let one trigger or cancel it, and confirm the app's Positions/Trades match. Until then run live strategies without stop-loss/target and manage exits yourself.
- [ ] `deployment/scripts/preflight.sh` passes; backups tested; the kill-switch drill done once.
- [ ] Then, and only then, set `LIVE_TRADING_ENABLED=true`, `DHAN_ENV=production` with the production token, restart, and verify **System Monitoring** shows target `production`.
