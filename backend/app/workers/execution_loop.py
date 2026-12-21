"""Execution worker: periodically reconciles active orders and positions with the broker.

Run: python -m app.workers.execution_loop
Single process on purpose: order state transitions must be serialized. Broker failures never crash the loop.
"""
import asyncio
import logging
import signal

from sqlalchemy import select

from app.brokers.base import BrokerError
from app.brokers.registry import get_broker
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.database.session import get_db
from app.execution.service import ExecutionService
from app.models import User
from app.services import heartbeat

log = logging.getLogger("execution_loop")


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
    while not stop.is_set():
        try:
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


if __name__ == "__main__":
    asyncio.run(main())
