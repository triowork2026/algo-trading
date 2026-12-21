"""Keeps the Dhan access tokens alive: renews each one shortly before its 24 h expiry (run by execution-worker only, so exactly
one process renews). An expired token cannot be renewed: the heartbeat and System Monitoring say so and the operator must
generate a new one (RUNBOOK). Tokens are never logged."""
import asyncio
import logging
from datetime import datetime, timezone

from app.brokers.base import BrokerAuthError, BrokerError
from app.brokers.dhan import tokens
from app.database.session import get_db
from app.services import heartbeat

log = logging.getLogger("token_renewal")
CHECK_S = 600


def roles_enabled(s) -> list[str]:
    """Order token only for a production Dhan account (the sandbox has its own token source); feed token whenever configured."""
    if s.broker != "dhan":
        return []
    out = []
    if s.dhan_env == "production" and s.dhan_client_id and s.dhan_access_token:
        out.append("order")
    if s.dhan_feed_client_id and s.dhan_feed_access_token:
        out.append("feed")
    return out


async def check_once(s, *, now: datetime | None = None, transport=None, store=None) -> str:
    """One pass: renew what is inside the renewal window. Returns the one-line summary used as the heartbeat message."""
    now = now or datetime.now(timezone.utc)
    parts = []
    for role in roles_enabled(s):
        st = tokens.status(role, s, now, store)
        note = ""
        if st["state"] == "expiring":
            try:
                await tokens.renew(role, s, store=store, transport=transport, now=now)
                st = tokens.status(role, s, now, store)
                note = " (renewed)"
            except BrokerAuthError as e:
                log.error("%s token renewal refused: %s", role, str(e)[:160])
                st = tokens.status(role, s, now, store)
                note = " RENEWAL REFUSED"
            except BrokerError as e:
                log.warning("%s token renewal failed: %s", role, str(e)[:160])
                note = " renewal failed, will retry"
        h = f"{st['remaining_s'] / 3600:.1f}h" if st["remaining_s"] is not None else "?"
        parts.append(f"{role}: {st['state']} {h}{note}")
    return "; ".join(parts) or "disabled: no Dhan production/feed token to renew"


async def run(stop: asyncio.Event, s=None, *, sleep_s: float = CHECK_S) -> None:
    from app.core.config import get_settings
    s = s or get_settings()
    while not stop.is_set():
        try:
            msg = await check_once(s)
        except Exception:  # noqa: BLE001 - the renewer must never die
            log.exception("token check failed")
            msg = "check failed (see logs)"
        db = next(get_db())
        try:
            heartbeat.beat(db, "token_renewal", msg)
        finally:
            db.close()
        try:
            await asyncio.wait_for(stop.wait(), sleep_s)
        except asyncio.TimeoutError:
            pass
