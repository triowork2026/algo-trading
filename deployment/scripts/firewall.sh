#!/usr/bin/env bash
# UFW baseline: only SSH, HTTP, HTTPS. Postgres/Redis are not published by compose.
# NOTE: Docker-published ports bypass UFW; compose only publishes 80/443 for this reason.
set -euo pipefail
ufw default deny incoming; ufw default allow outgoing
ufw allow 22/tcp; ufw allow 80/tcp; ufw allow 443/tcp
ufw --force enable
