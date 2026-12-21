# Deployment (Ubuntu Server 24.04, Docker Compose)

> Do not deploy for live trading until the compliance gate in COMPLIANCE.md is satisfied.

1. Install Docker Engine + compose plugin; run `deployment/scripts/firewall.sh` (SSH/80/443 only).
2. `cp .env.example .env`; set strong passwords, `SECRET_KEY`, `ENCRYPTION_KEY`. Keep `LIVE_TRADING_ENABLED=false`. `chmod 600 .env`. `PYTHON_UI_ENABLED` defaults to `false`: the Python strategy editor, its menu entry and all Python strategies are hidden in the UI, and the API refuses to create them (set `true` and restart `backend` to enable). Switching it off does not stop an already-active Python strategy; System Monitoring warns about those.
3. TLS: place `fullchain.pem` and `privkey.pem` in `deployment/nginx/certs/` (e.g. from Let's Encrypt/certbot).
4. `deployment/scripts/preflight.sh` (must print `preflight OK`), then `docker compose up -d --build` — the `migrate` service runs `alembic upgrade head` before the backend starts.
5. Create the single user: `docker compose exec backend python -m app.cli create-user you@example.com`.
6. Verify: `docker compose ps` (healthy), `curl -k https://localhost/api/v1/system/health`.

## Services
postgres, redis (internal network only, not published; reserved for later phases), backend, migrate, market-worker (Dhan feed; idles without `DHAN_FEED_*`), strategy-worker (evaluates active strategies), execution-worker (single process; healthcheck = fresh heartbeat), frontend, nginx. All `restart: unless-stopped`, json-file log rotation (10 MB x 5), containers run with `no-new-privileges` and all capabilities dropped (backend image runs as non-root uid 10001).

## Backup / restore
`deployment/scripts/backup.sh` (cron daily; gz dump, 30-day retention, mode 600). Restore: `deployment/scripts/restore.sh backups/<file>.sql.gz` (asks for confirmation; stops app services first). Test a restore on a scratch host before relying on it; copy backups off the server.

## Notes
 Run `docker compose exec backend` commands as the non-root `app` user. Update: `git pull && docker compose up -d --build`.

## Hardening in place
- Production refuses to start with a weak/missing `SECRET_KEY` (<32 chars), no `ENCRYPTION_KEY`, insecure cookies, `DEMO_MODE=true`, live trading with a non-Dhan broker, or `BROKER=dhan` without credentials.
- API docs (`/docs`, `/openapi.json`) are disabled in production.
- `.dockerignore` keeps every `.env`, key and certificate out of image layers.
- nginx: TLS 1.2+, HSTS, CSP, no framing, `server_tokens off`, 1 MB body limit, login limited to 10/min, API 30 req/s. The backend only trusts forwarded headers because it is reachable solely through nginx on the internal network.
- CI (`.github/workflows/ci.yml`): backend tests on Postgres, frontend typecheck/tests/build, and a guard against committed `.env` files or token-like strings.

See RUNBOOK.md for daily operation, incidents and the go-live checklist. Known remaining gaps: no off-site backup automation, no log shipping/alerting beyond the System Monitoring page, no live market feed.
