# Deployment (Ubuntu Server 24.04, Docker Compose)

> Do not deploy for live trading until the compliance gate in COMPLIANCE.md is satisfied.

1. Install Docker Engine + compose plugin; run `deployment/scripts/firewall.sh` (SSH/80/443 only).
2. `cp .env.example .env`; set strong passwords, `SECRET_KEY`, `ENCRYPTION_KEY`. Keep `LIVE_TRADING_ENABLED=false`. `chmod 600 .env`.
3. TLS: place `fullchain.pem` and `privkey.pem` in `deployment/nginx/certs/` (e.g. from Let's Encrypt/certbot).
4. `docker compose up -d --build` — the `migrate` service runs `alembic upgrade head` before the backend starts.
5. Create the single user: `docker compose exec backend python -m app.cli create-user you@example.com`.
6. Verify: `docker compose ps` (healthy), `curl -k https://localhost/api/v1/system/health`.

## Services
postgres, redis (internal network only, not published), backend, migrate, market-worker, strategy-worker, execution-worker (concurrency 1), frontend, nginx. All `restart: unless-stopped`.

## Backup / restore
`deployment/scripts/backup.sh` (cron daily; gz dump, 30-day retention, mode 600). Restore: `deployment/scripts/restore.sh backups/<file>.sql.gz` (asks for confirmation; stops app services first). Test a restore on a scratch host before relying on it; copy backups off the server.

## Notes
Workers currently run the Celery skeleton only; tasks arrive in later phases. Run `docker compose exec backend` commands as the non-root `app` user. Update: `git pull && docker compose up -d --build`.
