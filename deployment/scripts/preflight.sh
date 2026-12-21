#!/usr/bin/env bash
# Run before every `docker compose up`: refuses to continue if the deployment is unsafe or incomplete.
set -uo pipefail
cd "$(dirname "$0")/../.."
fail=0; bad() { echo "FAIL: $*"; fail=1; }
[ -f .env ] || { echo "FAIL: .env missing (cp .env.example .env)"; exit 1; }
[ "$(stat -c %a .env)" = "600" ] || bad ".env must be chmod 600"
grep -q "CHANGE_ME" .env && bad ".env still contains CHANGE_ME placeholders"
val() { grep -E "^$1=" .env | tail -1 | cut -d= -f2-; }
[ "$(val ENV)" = "production" ] || bad "ENV must be production"
[ "$(val SECRET_KEY | wc -c)" -gt 33 ] || bad "SECRET_KEY must be >= 32 chars"
[ -n "$(val ENCRYPTION_KEY)" ] || bad "ENCRYPTION_KEY empty"
[ "$(val COOKIE_SECURE)" = "true" ] || bad "COOKIE_SECURE must be true"
[ "$(val DEMO_MODE)" = "false" ] || bad "DEMO_MODE must be false"
if [ "$(val LIVE_TRADING_ENABLED)" = "true" ]; then
  echo "WARN: LIVE_TRADING_ENABLED=true. Confirm docs/COMPLIANCE.md and docs/RUNBOOK.md go-live checklist are complete."
  [ "$(val DHAN_ENV)" = "production" ] || bad "live trading enabled but DHAN_ENV is not production"
fi
[ -f deployment/nginx/certs/fullchain.pem ] && [ -f deployment/nginx/certs/privkey.pem ] || bad "TLS certs missing in deployment/nginx/certs"
git check-ignore -q .env || bad ".env is not git-ignored"
command -v docker >/dev/null || bad "docker not installed"
[ $fail -eq 0 ] && echo "preflight OK" || { echo "preflight FAILED"; exit 1; }
