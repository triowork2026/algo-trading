"""DhanHQ Live Order Update (WebSocket, JSON), built from docs.dhanhq.co/api/v2/order-update.

Endpoint wss://api-order-update.dhan.co. After connecting, send the login message (ClientId + Token, UserType SELF);
updates then arrive as {"Type": "order_alert", "Data": {...}}.
SECURITY MODEL: an update is only a *hint* that something changed. Nothing in it is trusted or written to the database:
the consumer re-fetches the order from the broker's REST API. The token travels in the login message (never in a URL)
and is never logged. Not verified against a live account (the sandbox does not document this feed).
"""
import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass

from app.brokers.base import BrokerAuthError, BrokerError

log = logging.getLogger(__name__)
URL = "wss://api-order-update.dhan.co"
_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
MAX_MESSAGE = 64 * 1024


@dataclass(frozen=True)
class OrderHint:
    order_no: str | None            # Dhan order id of the order that changed (a leg's own id for super-order legs)
    algo_order_no: str | None       # entry-leg order number for BO/CO/super-order legs
    correlation_id: str | None
    security_id: str | None
    status: str | None
    leg_no: int | None
    super_order: bool


def _id(v) -> str | None:
    s = "" if v is None else str(v).strip()
    return s if _ID.match(s) else None   # anything odd is dropped rather than passed on


def parse_update(raw: str | bytes) -> OrderHint | None:
    """Tolerant parser: returns None for anything that is not a well-formed order_alert."""
    if isinstance(raw, bytes):
        if len(raw) > MAX_MESSAGE:
            return None
        raw = raw.decode("utf-8", "replace")
    if len(raw) > MAX_MESSAGE:
        return None
    try:
        j = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(j, dict) or j.get("Type") != "order_alert" or not isinstance(j.get("Data"), dict):
        return None
    d = j["Data"]
    leg = d.get("LegNo")
    leg = leg if isinstance(leg, int) and not isinstance(leg, bool) else None
    status = d.get("Status")
    hint = OrderHint(_id(d.get("OrderNo")), _id(d.get("AlgoOrdNo")) if d.get("AlgoOrdNo") not in (None, "", "0", 0) else None,
                     _id(d.get("CorrelationId")), _id(d.get("SecurityId")), status[:24] if isinstance(status, str) else None,
                     leg, str(d.get("Remarks", "")).strip().lower() == "super order" or (leg in (2, 3)))
    return hint if (hint.order_no or hint.algo_order_no or hint.correlation_id or hint.security_id) else None


def login_message(client_id: str, token: str) -> str:
    return json.dumps({"LoginReq": {"MsgCode": 42, "ClientId": client_id, "Token": token}, "UserType": "SELF"})


class DhanOrderStream:
    def __init__(self, client_id: str, access_token: str, *, connect=None):
        if not client_id or not access_token:
            raise BrokerAuthError("Dhan client id and access token are required")
        self.client_id, self._token, self._connect = client_id, access_token, connect
        self.stats = {"messages": 0, "ignored": 0, "connects": 0}

    def __repr__(self) -> str:
        return f"DhanOrderStream(client_id={self.client_id}, token=***)"

    async def hints(self) -> AsyncIterator[OrderHint]:
        """One connection: yields hints until the socket closes, then raises BrokerError (the caller reconnects)."""
        if self._connect is None:
            import websockets
            self._connect = websockets.connect
        try:
            ws = await self._connect(URL, ping_interval=20, ping_timeout=20, max_size=MAX_MESSAGE)
        except Exception as e:  # noqa: BLE001 - never echo exception text: it could contain connection details
            raise BrokerError(f"order stream connect failed: {type(e).__name__}") from None
        self.stats["connects"] += 1
        try:
            await ws.send(login_message(self.client_id, self._token))
            while True:
                try:
                    msg = await ws.recv()
                except Exception as e:  # noqa: BLE001
                    raise BrokerError(f"order stream closed: {type(e).__name__}") from None
                self.stats["messages"] += 1
                h = parse_update(msg)
                if h is None:
                    self.stats["ignored"] += 1   # login acks, errors and anything unexpected
                    continue
                yield h
        finally:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
