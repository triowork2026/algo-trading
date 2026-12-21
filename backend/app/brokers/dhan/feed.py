"""DhanHQ Live Market Feed (WebSocket, binary), built only from the official docs (docs.dhanhq.co/api/v2/live-market-feed).

Read-only: this module never calls an order endpoint. It needs a token with the Data API plan; the sandbox has no feed.
Endpoint:  wss://api-feed.dhan.co?version=2&token=<token>&clientId=<id>&authType=2   (the token is in the URL: never log it)
Requests are JSON, responses are little-endian binary: 8-byte header (code u8, length i16, segment u8, security id i32) + payload.
We subscribe in Quote mode (RequestCode 17): it carries LTP, last trade time, cumulative volume.
NOT yet verified against live data: the epoch convention of LTT (see _tick_time) and whether one WS message can hold several packets.
"""
import asyncio
import json
import logging
import struct
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from app.brokers.base import BrokerAuthError, BrokerError, Tick

log = logging.getLogger(__name__)

FEED_URL = "wss://api-feed.dhan.co"
SEG_NAME = {0: "IDX_I", 1: "NSE_EQ", 2: "NSE_FNO", 4: "BSE_EQ", 5: "MCX_COMM", 8: "BSE_FNO"}
EXCHANGE_SEGMENT = {"NSE": "NSE_EQ", "BSE": "BSE_EQ"}
REQ_SUB_QUOTE, REQ_UNSUB_QUOTE = 17, 18
MAX_PER_MESSAGE = 100          # docs: at most 100 instruments per JSON message
MAX_PER_CONNECTION = 5000
MAX_FUTURE_SKEW_S = 600        # a trade time this far ahead of our clock is not believable: drop the tick
AUTH_CODES = {806, 807, 808, 809, 810}   # Data API error annexure: not subscribed / expired / invalid
DISCONNECT_TEXT = {800: "internal server error", 804: "instrument limit exceeded", 805: "too many connections/requests",
                   806: "Data APIs not subscribed", 807: "access token expired", 808: "authentication failed",
                   809: "access token invalid", 810: "client id invalid", 813: "invalid security id", 814: "invalid request"}

# code -> total packet size in bytes (header included), from the packet tables in the docs
PACKET_SIZE = {2: 16, 4: 50, 5: 12, 6: 16, 8: 162, 50: 10}
HEADER = struct.Struct("<BhBi")


@dataclass(frozen=True)
class Packet:
    code: int
    segment: str
    security_id: str
    ltp: Decimal | None = None
    ltt: int | None = None            # epoch seconds as sent
    cum_volume: int | None = None     # quote/full only
    prev_close: Decimal | None = None
    disconnect_code: int | None = None


def _px(v: float) -> Decimal:
    return Decimal(repr(round(v, 2)))  # float32 -> 2dp (NSE/BSE equity prices have at most 2 decimals)


def parse_message(buf: bytes) -> tuple[list[Packet], int]:
    """Parse one WebSocket binary message. Returns (packets, bytes_left_unparsed). Unknown packet codes stop parsing
    (we cannot know their size) and are reported via the second value."""
    out, pos = [], 0
    while len(buf) - pos >= HEADER.size:
        code, _length, seg, sid = HEADER.unpack_from(buf, pos)
        size = PACKET_SIZE.get(code)
        if size is None or len(buf) - pos < size:
            break
        body = pos + HEADER.size
        segment, security = SEG_NAME.get(seg, f"SEG{seg}"), str(sid)
        if code == 2:
            ltp, ltt = struct.unpack_from("<fi", buf, body)
            out.append(Packet(2, segment, security, ltp=_px(ltp), ltt=ltt))
        elif code in (4, 8):
            ltp, _ltq, ltt, _atp, vol = struct.unpack_from("<fhifi", buf, body)
            out.append(Packet(code, segment, security, ltp=_px(ltp), ltt=ltt, cum_volume=vol))
        elif code == 6:
            pc, _oi = struct.unpack_from("<fi", buf, body)
            out.append(Packet(6, segment, security, prev_close=_px(pc)))
        elif code == 5:
            out.append(Packet(5, segment, security))
        elif code == 50:
            (reason,) = struct.unpack_from("<h", buf, body)
            out.append(Packet(50, segment, security, disconnect_code=reason))
        pos += size
    return out, len(buf) - pos


def subscription_messages(request_code: int, items: list[tuple[str, str]]) -> list[str]:
    """items: [(ExchangeSegment, SecurityId)] -> JSON messages of at most 100 instruments each."""
    return [json.dumps({"RequestCode": request_code, "InstrumentCount": len(chunk),
                        "InstrumentList": [{"ExchangeSegment": s, "SecurityId": i} for s, i in chunk]})
            for chunk in (items[n:n + MAX_PER_MESSAGE] for n in range(0, len(items), MAX_PER_MESSAGE))]


class DhanMarketFeed:
    """Same surface the MarketDataService expects from a broker (authenticate/subscribe/stream), nothing else."""

    name = "dhan-feed"
    is_mock = False

    def __init__(self, client_id: str, access_token: str, segments: dict[str, str] | None = None, *, connect=None,
                 clock=time.time, credentials=None):
        if not client_id or not access_token:
            raise BrokerAuthError("Dhan feed client id and access token are required")
        self.client_id, self._token = client_id, access_token
        self._credentials = credentials   # optional callable -> (client_id, token): re-read on every (re)connect so renewals are picked up
        self.segments: dict[str, str] = dict(segments or {})   # security id -> exchange segment (NSE_EQ/BSE_EQ)
        self._wanted: set[str] = set()
        self._ws = None
        self._connect = connect
        self._clock = clock
        self._cum: dict[tuple[str, str], int] = {}
        self.stats = {"ticks": 0, "dropped_future": 0, "dropped_unsubscribed": 0, "unparsed_bytes": 0, "reconnects": 0}

    def __repr__(self) -> str:
        return f"DhanMarketFeed(client_id={self.client_id}, token=***)"

    async def authenticate(self) -> None:
        return None  # credentials are validated by the server when the socket opens

    def _items(self, tokens) -> list[tuple[str, str]]:
        out = []
        for t in tokens:
            seg = self.segments.get(t)
            if seg is None:
                raise BrokerError(f"unknown instrument token {t}: no exchange segment known")
            out.append((seg, t))
        return out

    async def subscribe_instruments(self, broker_tokens: list[str]) -> None:
        new = set(broker_tokens) - self._wanted
        if len(self._wanted) + len(new) > MAX_PER_CONNECTION:
            raise BrokerError("Dhan limit: 5000 instruments per connection")
        items = self._items(sorted(new))
        self._wanted |= new
        if self._ws is not None:
            for m in subscription_messages(REQ_SUB_QUOTE, items):
                await self._ws.send(m)

    async def unsubscribe_instruments(self, broker_tokens: list[str]) -> None:
        gone = set(broker_tokens) & self._wanted
        self._wanted -= gone
        if self._ws is not None and gone:
            for m in subscription_messages(REQ_UNSUB_QUOTE, self._items(sorted(gone))):
                await self._ws.send(m)

    def _url(self) -> str:
        if self._credentials:
            cid, tok = self._credentials()
            if cid and tok:
                self.client_id, self._token = cid, tok
        return f"{FEED_URL}?version=2&token={self._token}&clientId={self.client_id}&authType=2"

    def _tick_time(self, ltt: int | None) -> datetime | None:
        """LTT is documented as EPOCH. Ticks stamped far in the future are dropped (likely a timezone/epoch mismatch);
        stale stamps are kept as-is so stale prices stay visibly stale. Verify with real data before relying on it."""
        now = self._clock()
        if ltt is None or ltt <= 0:
            return datetime.fromtimestamp(now, timezone.utc)
        if ltt - now > MAX_FUTURE_SKEW_S:
            return None
        return datetime.fromtimestamp(ltt, timezone.utc)

    def _to_ticks(self, packets: list[Packet]) -> list[Tick]:
        ticks = []
        for p in packets:
            if p.code == 50:
                reason = p.disconnect_code or 0
                msg = f"feed disconnected by server: {reason} {DISCONNECT_TEXT.get(reason, '')}".strip()
                raise (BrokerAuthError(msg) if reason in AUTH_CODES else BrokerError(msg))
            if p.code not in (2, 4, 8) or p.ltp is None:
                continue
            if self.segments.get(p.security_id) != p.segment or p.security_id not in self._wanted:
                self.stats["dropped_unsubscribed"] += 1
                continue
            ts = self._tick_time(p.ltt)
            if ts is None:
                self.stats["dropped_future"] += 1
                continue
            vol = 0
            if p.cum_volume is not None:   # cumulative day volume -> volume traded since the previous packet
                key = (p.segment, p.security_id)
                prev = self._cum.get(key)
                vol = max(p.cum_volume - prev, 0) if prev is not None else 0
                self._cum[key] = p.cum_volume
            self.stats["ticks"] += 1
            ticks.append(Tick(p.security_id, ts, p.ltp, vol))
        return ticks

    async def connect_market_stream(self) -> AsyncIterator[Tick]:  # type: ignore[override]
        if self._connect is None:
            import websockets
            self._connect = websockets.connect
        try:
            ws = await self._connect(self._url(), ping_interval=20, ping_timeout=20, max_size=1 << 20)
        except Exception as e:  # noqa: BLE001 - never include the URL (it carries the token)
            raise BrokerError(f"feed connect failed: {type(e).__name__}") from None
        self._ws, self._cum = ws, {}
        try:
            for m in subscription_messages(REQ_SUB_QUOTE, self._items(sorted(self._wanted))):
                await ws.send(m)
            while True:
                try:
                    msg = await ws.recv()
                except Exception as e:  # noqa: BLE001
                    raise BrokerError(f"feed closed: {type(e).__name__}") from None
                if isinstance(msg, str):
                    continue   # the feed only sends binary frames
                packets, left = parse_message(msg)
                if left:
                    self.stats["unparsed_bytes"] += left
                    log.warning("dhan feed: %d unparsed bytes (unknown packet code?)", left)
                for t in self._to_ticks(packets):
                    yield t
                    await asyncio.sleep(0)
        finally:
            self._ws = None
            self.stats["reconnects"] += 1
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
