"""Execution worker: periodically reconciles active orders and positions with the broker.

Run: python -m app.workers.execution_loop
Single process on purpose: order state transitions must be serialized. Broker failures never crash the loop.
"""
import asyncio
import logging
import signal

from sqlalchemy import select

from app.brokers.base import BrokerAuthError, BrokerError
from app.brokers.dhan import tokens
from app.brokers.dhan.order_stream import DhanOrderStream, OrderHint
from app.brokers.registry import get_broker
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.database.session import get_db
from app.execution.service import ExecutionService
from app.models import User
from app.services import heartbeat
from app.workers import token_renewal

log = logging.getLogger("execution_loop")
LOCK = asyncio.Lock()   # order state changes are serialized: the 30 s poll and stream-triggered syncs never interleave
STREAM = {"state": "disabled"}


def stream_disabled_reason(s) -> str | None:
    """The order-update stream is for a real Dhan production account only (the sandbox does not document it)."""
    if s.broker != "dhan":
        return "disabled: not a Dhan broker"
    if s.dhan_env != "production" or not s.live_trading_enabled:
        return "disabled: production Dhan with LIVE_TRADING_ENABLED only (polling every 30 s is active)"
    if not (s.dhan_client_id and s.dhan_access_token):
        return "disabled: Dhan order credentials missing"
    return None


async def handle_hint(hint: OrderHint) -> dict:
    s = get_settings()
    async with LOCK:
        db = next(get_db())
        try:
            broker = get_broker(s.broker)
            try:
                user = db.scalars(select(User).order_by(User.created_at)).first()
                return await ExecutionService(db, broker).apply_hint(hint, user)
            finally:
                close = getattr(broker, "aclose", None)
                if close:
                    await close()
        finally:
            db.close()


def _beat_stream(state: str) -> None:
    db = next(get_db())
    try:
        heartbeat.beat(db, "order_stream", state)
    finally:
        db.close()


async def run_stream(stop: asyncio.Event, make_stream=None, sleep=asyncio.sleep) -> None:
    """Connect, consume hints, reconnect with backoff. After every (re)connect a full reconcile closes the gap of missed pushes."""
    s = get_settings()
    why = stream_disabled_reason(s)
    if why:
        STREAM["state"] = why
        while not stop.is_set():
            _beat_stream(why)
            try:
                await asyncio.wait_for(stop.wait(), 30)
            except asyncio.TimeoutError:
                pass
        return
    backoff = 1.0
    while not stop.is_set():
        creds = tokens.resolve("order", s)   # a renewed token replaces the .env one
        stream = make_stream() if make_stream else DhanOrderStream(creds.client_id, creds.token)
        try:
            STREAM["state"] = "connected"
            _beat_stream("connected")
            try:
                async with LOCK:
                    await tick()   # catch up on anything missed while disconnected
            except BrokerError as e:
                log.warning("post-connect reconcile failed: %s", str(e)[:150])
            async for hint in stream.hints():
                backoff = 1.0
                try:
                    await handle_hint(hint)
                except Exception:  # noqa: BLE001 - one bad update must not drop the stream
                    log.exception("order hint handling failed")
        except asyncio.CancelledError:
            raise
        except BrokerAuthError as e:
            STREAM["state"] = f"disconnected: {str(e)[:100]}"
            if not make_stream and tokens.resolve("order", s).token != creds.token:
                backoff = 1.0               # the token was renewed/replaced meanwhile: reconnect right away
            else:
                backoff = max(backoff, 120.0)   # a bad/expired token: do not hammer the server
        except BrokerError as e:
            STREAM["state"] = f"disconnected: {str(e)[:100]}"
        if stop.is_set():
            break
        _beat_stream(STREAM["state"] if STREAM["state"].startswith("disconnected") else "disconnected: stream ended")
        try:
            await asyncio.wait_for(stop.wait(), backoff)
        except asyncio.TimeoutError:
            pass
        backoff = min(backoff * 2, 60.0)


async def stream_heartbeat(stop: asyncio.Event) -> None:
    while not stop.is_set():
        if STREAM["state"] == "connected":
            _beat_stream("connected")
        try:
            await asyncio.wait_for(stop.wait(), 30)
        except asyncio.TimeoutError:
            pass


async def tick() -> dict:
    s = get_settings()
    db = next(get_db())
    try:
        broker = get_broker(s.broker)
        try:
            svc = ExecutionService(db, broker)
            out = {"orders": await svc.reconcile_orders()}
            user = db.scalars(select(User).order_by(User.created_at)).first()
            if user:
                out["positions"] = await svc.reconcile_positions(user)
            heartbeat.beat(db, "execution_loop", "reconcile ok")
            return out
        finally:
            close = getattr(broker, "aclose", None)
            if close:
                await close()

    finally:
        db.close()


def _beat_failed(msg: str) -> None:
    db = next(get_db())
    try:
        heartbeat.beat(db, "execution_loop", msg)
    finally:
        db.close()


async def main(interval_s: float = 30.0) -> None:
    configure_logging()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    tasks = [asyncio.create_task(run_stream(stop)), asyncio.create_task(stream_heartbeat(stop)),
             asyncio.create_task(token_renewal.run(stop))]
    while not stop.is_set():
        try:
            async with LOCK:
                r = await tick()
            log.info("reconcile ok: orders=%s positions_discrepancies=%d", r["orders"],
                     len(r.get("positions", {}).get("discrepancies", [])))
        except BrokerError as e:
            log.warning("reconcile skipped, broker error: %s", str(e)[:200])
            _beat_failed(f"broker error: {str(e)[:150]}")
        except Exception:  # noqa: BLE001 - the loop must survive anything
            log.exception("reconcile failed")
        try:
            await asyncio.wait_for(stop.wait(), interval_s)
        except asyncio.TimeoutError:
            pass
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
