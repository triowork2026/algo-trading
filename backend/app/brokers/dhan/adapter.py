"""DhanHQ v2 adapter (REST). Built from the official docs (docs.dhanhq.co/api/v2, sandbox section).

Safety:
- Defaults to the SANDBOX base URL; production needs allow_production=True (registry sets it only when
  LIVE_TRADING_ENABLED=true). Sandbox and production tokens must not be mixed (per Dhan docs).
- Token only in the `access-token` header; never logged or included in errors/repr.
- Writes (place/modify/cancel) that fail with a timeout/network error/5xx/unparseable 2xx raise BrokerTimeout:
  the outcome is UNKNOWN and the caller must check the order book (find_order_by_tag) before any retry.
- Not implemented yet: live market WebSocket, postback/order-update WebSocket.
Items inferred rather than documented are marked ASSUMPTION and must be verified against the sandbox."""
import asyncio
import csv
import io
import logging
import re
import time
from collections.abc import AsyncIterator
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal

import httpx

from app.brokers.base import (BracketInfo, BrokerAdapter, BrokerAuthError, LegInfo, BrokerError, BrokerTimeout, Funds, HoldingInfo,
                              InstrumentInfo, OrderInfo, OrderRequest, PositionInfo, Profile, RawCandle, Tick)
from app.market_data.sessions import IST

log = logging.getLogger(__name__)

SANDBOX_URL = "https://sandbox.dhan.co/v2"
PRODUCTION_URL = "https://api.dhan.co/v2"
SCRIP_MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"  # compact CSV (official docs)

SEGMENT = {"NSE": "NSE_EQ", "BSE": "BSE_EQ"}
# Intraday intervals documented: 1, 5, 15, 25, 60. 3m/30m are built from 1m by the market-data layer.
INTRADAY_INTERVAL = {"1m": "1", "5m": "5", "15m": "15", "1h": "60"}
MAX_INTRADAY_DAYS = 90  # documented per-request limit
# ASSUMPTION (adapter policy): tradable cash-equity series. NSE "EQ"; BSE groups "A","B".
EQUITY_SERIES = {"NSE": {"EQ"}, "BSE": {"A", "B"}}
STATUS_MAP = {"TRANSIT": "OPEN", "PENDING": "OPEN", "MODIFIED": "OPEN", "TRIGGERED": "OPEN",
              "PART_TRADED": "PARTIAL", "TRADED": "FILLED", "REJECTED": "REJECTED",
              "CANCELLED": "CANCELLED", "EXPIRED": "CANCELLED"}
_TAG_BAD = re.compile(r"[^a-zA-Z0-9_\-]")  # docs: a-zA-Z0-9-_
# Docs say correlationId max is 30 chars, but the SANDBOX rejects >25 with DH-905 (verified 2026-12-21). Use 25.
MAX_TAG_LEN = 25


class _Limiter:
    def __init__(self, min_interval: float):
        self.min, self._last, self._lock = min_interval, 0.0, asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            delay = self._last + self.min - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()


class DhanBroker(BrokerAdapter):
    name = "dhan"
    is_mock = False

    def __init__(self, client_id: str, access_token: str, environment: str = "sandbox", *,
                 allow_production: bool = False, transport: httpx.AsyncBaseTransport | None = None,
                 timeout: float = 10.0, order_interval_s: float = 0.1, data_interval_s: float = 0.2):
        if environment not in ("sandbox", "production"):
            raise ValueError("environment must be 'sandbox' or 'production'")
        if environment == "production" and not allow_production:
            raise BrokerError("production Dhan access is disabled (requires LIVE_TRADING_ENABLED and the compliance gate)")
        if not client_id or not access_token:
            raise BrokerAuthError("Dhan client id and access token are required")
        self.environment, self.client_id = environment, client_id
        self._token = access_token
        self.base = SANDBOX_URL if environment == "sandbox" else PRODUCTION_URL
        self._http = httpx.AsyncClient(base_url=self.base, timeout=timeout, transport=transport,
                                       headers={"access-token": access_token, "Content-Type": "application/json",
                                                "Accept": "application/json"})
        self._order_lim, self._data_lim = _Limiter(order_interval_s), _Limiter(data_interval_s)
        self._instruments: list[InstrumentInfo] | None = None

    def __repr__(self) -> str:
        return f"DhanBroker(env={self.environment}, client_id={self.client_id}, token=***)"

    @property
    def is_sandbox(self) -> bool:
        return self.environment == "sandbox"

    async def aclose(self) -> None:
        await self._http.aclose()

    # ---------------------------------------------------------------- transport
    async def _request(self, method: str, path: str, *, json=None, write: bool = False, data: bool = False):
        await (self._data_lim if data else self._order_lim).wait()
        try:
            r = await self._http.request(method, path, json=json)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            what = type(e).__name__
            raise (BrokerTimeout(f"{method} {path}: {what}; outcome unknown") if write
                   else BrokerError(f"{method} {path}: {what}")) from None
        if r.status_code in (200, 201, 202):
            if not r.content:
                return None
            try:
                return r.json()
            except ValueError:
                raise (BrokerTimeout(f"{method} {path}: unparseable response; outcome unknown") if write
                       else BrokerError(f"{method} {path}: unparseable response")) from None
        code, msg = self._error_fields(r)
        text = f"{method} {path}: HTTP {r.status_code} {code} {msg}".strip()
        if r.status_code == 401 or code == "DH-901":
            raise BrokerAuthError(text)
        if r.status_code >= 500:
            raise (BrokerTimeout(text + "; outcome unknown") if write else BrokerError(text))
        raise BrokerError(text)  # 4xx incl. DH-904 rate limit: the request was not processed

    @staticmethod
    def _error_fields(r: httpx.Response) -> tuple[str, str]:
        try:
            j = r.json()
            return str(j.get("errorCode", ""))[:20], str(j.get("errorMessage", ""))[:200]
        except Exception:  # noqa: BLE001
            return "", ""

    # ---------------------------------------------------------------- account
    async def authenticate(self) -> None:
        """Validates the token AND verifies the account identity (fund-limit response carries dhanClientId)."""
        j = await self._request("GET", "/fundlimit")
        got = str((j or {}).get("dhanClientId", ""))
        if got != self.client_id:
            raise BrokerAuthError("token belongs to a different Dhan client than the configured one"
                                  if got else "could not verify account identity")

    async def get_profile(self) -> Profile:
        if self.is_sandbox:  # /profile is not in the documented sandbox-enabled list
            return Profile(self.client_id, "Dhan sandbox client")
        j = await self._request("GET", "/profile") or {}
        # Response fields are not documented; do not rely on them beyond the configured id.
        return Profile(self.client_id, str(j.get("dhanClientName") or j.get("name") or ""))

    async def get_funds(self) -> Funds:
        j = await self._request("GET", "/fundlimit") or {}
        avail = Decimal(str(j.get("availabelBalance", 0)))  # sic: spelled this way in Dhan's API
        used = Decimal(str(j.get("utilizedAmount", 0)))
        return Funds(available=avail, used_margin=used, total=avail + used)

    # ---------------------------------------------------------------- instruments
    async def get_instruments(self) -> list[InstrumentInfo]:
        if self._instruments is None:
            await self._data_lim.wait()
            try:
                async with httpx.AsyncClient(timeout=120, transport=self._http._transport) as c:  # noqa: SLF001
                    r = await c.get(SCRIP_MASTER_URL)
                r.raise_for_status()
            except httpx.HTTPError as e:
                raise BrokerError(f"instrument master download failed: {type(e).__name__}") from None
            self._instruments = parse_scrip_master(r.text)
        return list(self._instruments)

    # ---------------------------------------------------------------- history
    async def get_historical_data(self, broker_token: str, timeframe: str, start: datetime, end: datetime,
                                  exchange: str = "NSE") -> list[RawCandle]:
        seg = SEGMENT.get(exchange)
        if seg is None:
            raise BrokerError(f"unsupported exchange {exchange}")
        s, e = start.astimezone(IST), end.astimezone(IST)
        if timeframe == "1d":
            body = {"securityId": broker_token, "exchangeSegment": seg, "instrument": "EQUITY", "expiryCode": 0,
                    "oi": "false", "fromDate": s.date().isoformat(), "toDate": (e.date() + timedelta(days=1)).isoformat()}
            j = await self._request("POST", "/charts/historical", json=body, data=True) or {}
            out = self._candles(j, s, e, daily=True)
            return out
        if timeframe not in INTRADAY_INTERVAL:
            raise BrokerError(f"timeframe {timeframe} is not served by Dhan; derive it from 1m candles")
        out: list[RawCandle] = []
        cur = s.date()
        while cur <= e.date():
            chunk_end = min(cur + timedelta(days=MAX_INTRADAY_DAYS - 1), e.date())
            body = {"securityId": broker_token, "exchangeSegment": seg, "instrument": "EQUITY",
                    "interval": INTRADAY_INTERVAL[timeframe], "oi": "false", "fromDate": cur.isoformat(),
                    "toDate": (chunk_end + timedelta(days=1)).isoformat()}  # +1: safe whether toDate is inclusive or not
            j = await self._request("POST", "/charts/intraday", json=body, data=True) or {}
            out.extend(self._candles(j, s, e, daily=False))
            cur = chunk_end + timedelta(days=1)
        return sorted({c.ts: c for c in out}.values(), key=lambda c: c.ts)

    @staticmethod
    def _candles(j: dict, start: datetime, end: datetime, daily: bool) -> list[RawCandle]:
        cols = ("open", "high", "low", "close", "volume", "timestamp")
        if any(k not in j for k in cols):
            return [] if not j or all(not j.get(k) for k in cols) else _bad("history response is missing fields")
        n = len(j["timestamp"])
        if any(len(j[k]) != n for k in cols):
            _bad("history arrays have different lengths")
        out = []
        for i in range(n):
            ts = datetime.fromtimestamp(int(j["timestamp"][i]), tz=timezone.utc).astimezone(IST)
            # Fail loudly on an unexpected epoch base instead of silently mis-dating candles.
            if ts.date() < start.date() - timedelta(days=2) or ts.date() > end.date() + timedelta(days=2):
                _bad("candle timestamp outside the requested range (unexpected epoch?)")
            if daily:  # ASSUMPTION: daily candle belongs to the trading date; anchor it at the session open
                ts = datetime.combine(ts.date(), dtime(9, 15), IST)
            if start <= ts <= end or daily:
                out.append(RawCandle(ts, *(Decimal(str(j[k][i])) for k in ("open", "high", "low", "close")),
                                     int(j["volume"][i])))
        return out  # ASSUMPTION: intraday `timestamp` is the candle OPEN time. Verify against sandbox data.

    # ---------------------------------------------------------------- stream (not yet)
    def connect_market_stream(self) -> AsyncIterator[Tick]:
        raise NotImplementedError("Dhan Live Market Feed is not implemented yet (needs Data API plan + packet verification)")

    async def subscribe_instruments(self, broker_tokens: list[str]) -> None:
        raise NotImplementedError("Dhan Live Market Feed is not implemented yet")

    async def unsubscribe_instruments(self, broker_tokens: list[str]) -> None:
        raise NotImplementedError("Dhan Live Market Feed is not implemented yet")

    # ---------------------------------------------------------------- orders
    def normalize_tag(self, tag: str) -> str:
        return _TAG_BAD.sub("", tag)[:MAX_TAG_LEN]

    async def place_order(self, req: OrderRequest) -> str:
        if req.side not in ("BUY", "SELL") or req.quantity <= 0:
            raise BrokerError("invalid order")
        if req.exchange not in SEGMENT:
            raise BrokerError(f"unsupported exchange {req.exchange}")
        if req.order_type not in ("MARKET", "LIMIT"):
            raise BrokerError("only MARKET and LIMIT orders are supported")
        if req.order_type == "LIMIT" and (req.price is None or req.price <= 0):
            raise BrokerError("LIMIT order requires a positive price")
        if req.product not in ("CNC", "INTRADAY"):
            raise BrokerError("only CNC and INTRADAY products are supported")
        body = {"dhanClientId": self.client_id, "transactionType": req.side, "exchangeSegment": SEGMENT[req.exchange],
                "productType": req.product, "orderType": req.order_type, "validity": "DAY",
                "securityId": req.broker_token, "quantity": req.quantity, "disclosedQuantity": 0,
                "price": float(req.price) if req.order_type == "LIMIT" else 0, "triggerPrice": 0,
                "afterMarketOrder": False}
        if req.tag:
            body["correlationId"] = self.normalize_tag(req.tag)
        j = await self._request("POST", "/orders", json=body, write=True)
        oid = (j or {}).get("orderId") if isinstance(j, dict) else None
        if not oid:  # accepted-looking response without an id: do not assume anything
            raise BrokerTimeout("place_order response had no orderId; outcome unknown")
        if str(j.get("orderStatus", "")) == "REJECTED":
            raise BrokerError("order rejected by broker")
        return str(oid)

    # ---------------------------------------------------------------- bracket = Dhan "Super Order"
    # Built from docs.dhanhq.co/api/v2/super-orders. NOT available in the sandbox (not in its endpoint list), so none of
    # this has been exercised against a live Dhan environment: verify with a 1-share order before relying on it.
    @property
    def supports_brackets(self) -> bool:  # type: ignore[override]
        return not self.is_sandbox

    async def place_bracket(self, req: OrderRequest, stop_price: Decimal, target_price: Decimal,
                            trailing_jump: Decimal | None = None) -> str:
        if not self.supports_brackets:
            raise BrokerError("Dhan sandbox has no Super Order endpoints; bracket orders need the production environment")
        if req.side != "BUY" or req.quantity <= 0:
            raise BrokerError("bracket orders are long-only (BUY)")
        if req.exchange not in SEGMENT:
            raise BrokerError(f"unsupported exchange {req.exchange}")
        if req.order_type != "LIMIT" or req.price is None or req.price <= 0:
            raise BrokerError("bracket entry must be a LIMIT order with a price")
        if req.product not in ("CNC", "INTRADAY"):
            raise BrokerError("only CNC and INTRADAY products are supported")
        if not (0 < stop_price < req.price < target_price):
            raise BrokerError("need 0 < stop < entry < target")
        if trailing_jump is not None and not (0 < trailing_jump < req.price - stop_price + (target_price - req.price)):
            raise BrokerError("trailing jump must be positive and smaller than the stop-to-target range")
        body = {"dhanClientId": self.client_id, "transactionType": "BUY", "exchangeSegment": SEGMENT[req.exchange],
                "productType": req.product, "orderType": "LIMIT", "securityId": req.broker_token, "quantity": req.quantity,
                "price": float(req.price), "targetPrice": float(target_price), "stopLossPrice": float(stop_price),
                # docs list trailingJump as required: 0 = no trailing; otherwise the rupee step by which the stop trails (UNVERIFIED semantics)
                "trailingJump": float(trailing_jump) if trailing_jump else 0}
        if req.tag:
            body["correlationId"] = self.normalize_tag(req.tag)
        j = await self._request("POST", "/super/orders", json=body, write=True)
        oid = (j or {}).get("orderId") if isinstance(j, dict) else None
        if not oid:
            raise BrokerTimeout("place_bracket response had no orderId; outcome unknown")
        if str(j.get("orderStatus", "")) == "REJECTED":
            raise BrokerError("bracket order rejected by broker")
        return str(oid)

    async def get_bracket(self, broker_order_id: str) -> BracketInfo:
        j = await self._request("GET", "/super/orders")
        rows = j if isinstance(j, list) else []
        row = next((r for r in rows if isinstance(r, dict) and str(r.get("orderId")) == str(broker_order_id)), None)
        if row is None:
            raise BrokerError("super order not found in today's super order book")
        entry = parse_order(row)
        if str(row.get("orderStatus")) == "CLOSED":   # documented value; treat as finished only if fully filled, else flag
            entry.status = "FILLED" if entry.filled_quantity >= entry.quantity > 0 else "UNKNOWN"
        legs = []
        for lg in row.get("legDetails") or []:
            st = {"PENDING": "OPEN", "TRANSIT": "OPEN", "MODIFIED": "OPEN", "TRIGGERED": "OPEN", "PART_TRADED": "PARTIAL",
                  "TRADED": "FILLED", "REJECTED": "REJECTED", "CANCELLED": "CANCELLED", "EXPIRED": "CANCELLED",
                  "CLOSED": "CANCELLED"}.get(str(lg.get("orderStatus")), "UNKNOWN")
            nz = lambda v: Decimal(str(v)) if v not in (None, "", 0, 0.0) else None  # noqa: E731
            legs.append(LegInfo(str(lg.get("legName", "")), st, int(lg.get("quantity") or 0), int(lg.get("remainingQuantity") or 0),
                                nz(lg.get("price")), nz(lg.get("triggerPrice")), None))   # fill price is not in legDetails
        return BracketInfo(entry, legs)

    async def cancel_bracket_leg(self, broker_order_id: str, leg: str) -> None:
        if leg not in ("TARGET_LEG", "STOP_LOSS_LEG", "ENTRY_LEG"):
            raise BrokerError("unknown bracket leg")
        await self._request("DELETE", f"/super/orders/{broker_order_id}/{leg}", write=True)

    async def modify_order(self, broker_order_id: str, quantity: int | None = None, price: Decimal | None = None) -> None:
        cur = await self._get_order_raw(broker_order_id)  # orderType and validity are required by the API
        body = {"dhanClientId": self.client_id, "orderId": broker_order_id, "orderType": cur["orderType"],
                "validity": cur["validity"]}
        if quantity is not None:
            body["quantity"] = quantity
        if price is not None:
            body["price"] = float(price)
        await self._request("PUT", f"/orders/{broker_order_id}", json=body, write=True)

    async def cancel_order(self, broker_order_id: str) -> None:
        await self._request("DELETE", f"/orders/{broker_order_id}", write=True)

    async def _get_order_raw(self, oid: str) -> dict:
        j = await self._request("GET", f"/orders/{oid}")
        if isinstance(j, list):
            j = j[0] if j else None
        if not isinstance(j, dict):
            raise BrokerError("order not found")
        return j

    async def get_orders(self) -> list[OrderInfo]:
        j = await self._request("GET", "/orders") or []
        return [parse_order(o) for o in j]

    async def get_order_status(self, broker_order_id: str) -> OrderInfo:
        return parse_order(await self._get_order_raw(broker_order_id))

    async def find_order_by_tag(self, tag: str) -> OrderInfo | None:
        """Order book first, then GET /orders/external/{correlationId}.
        None only means "not seen" - it is NOT proof the order was never placed: on Dhan's SANDBOX both the order
        book and the correlation lookup return nothing even for existing orders (verified 2026-12-21)."""
        found = await super().find_order_by_tag(tag)
        if found:
            return found
        try:
            j = await self._request("GET", f"/orders/external/{self.normalize_tag(tag)}")
        except BrokerAuthError:
            raise
        except BrokerError:
            return None  # 404 / not found
        j = j[0] if isinstance(j, list) and j else j
        return parse_order(j) if isinstance(j, dict) and j.get("orderId") else None

    # ---------------------------------------------------------------- portfolio
    async def get_positions(self) -> list[PositionInfo]:
        j = await self._request("GET", "/positions") or []
        out = []
        for p in j:
            qty = int(p.get("netQty", 0))
            if qty == 0 or p.get("positionType") == "CLOSED":
                continue
            avg = p.get("buyAvg") if qty > 0 else p.get("sellAvg")
            out.append(PositionInfo(str(p["securityId"]), qty, Decimal(str(avg or p.get("costPrice") or 0))))
        return out

    async def get_holdings(self) -> list[HoldingInfo]:
        j = await self._request("GET", "/holdings") or []
        return [HoldingInfo(str(h["securityId"]), int(h.get("totalQty", 0)), Decimal(str(h.get("avgCostPrice", 0))))
                for h in j if int(h.get("totalQty", 0)) > 0]


def _bad(msg: str):
    raise BrokerError(msg)


def parse_order(o: dict) -> OrderInfo:
    status = STATUS_MAP.get(str(o.get("orderStatus", "")), "UNKNOWN")  # unknown => reconciler must look at it
    avg = o.get("averageTradedPrice")
    return OrderInfo(broker_order_id=str(o["orderId"]), status=status, side=str(o.get("transactionType", "")),
                     quantity=int(o.get("quantity", 0)), filled_quantity=int(o.get("filledQty") or 0),
                     avg_price=Decimal(str(avg)) if avg else None, tag=str(o.get("correlationId") or ""),
                     broker_token=str(o.get("securityId", "")),
                     raw={k: o.get(k) for k in ("orderStatus", "omsErrorCode", "omsErrorDescription", "updateTime")})


def parse_scrip_master(text: str) -> list[InstrumentInfo]:
    """Compact scrip-master CSV; column names verified against the official file's header."""
    rd = csv.DictReader(io.StringIO(text))
    need = {"SEM_EXM_EXCH_ID", "SEM_SEGMENT", "SEM_SMST_SECURITY_ID", "SEM_INSTRUMENT_NAME", "SEM_TRADING_SYMBOL",
            "SEM_LOT_UNITS", "SEM_TICK_SIZE", "SEM_SERIES", "SM_SYMBOL_NAME"}
    if not need <= set(rd.fieldnames or []):
        raise BrokerError("unexpected instrument master format: missing " + ", ".join(sorted(need - set(rd.fieldnames or []))))
    out = []
    for r in rd:
        ex = r["SEM_EXM_EXCH_ID"]
        if r["SEM_SEGMENT"] != "E" or r["SEM_INSTRUMENT_NAME"] != "EQUITY" or r["SEM_SERIES"] not in EQUITY_SERIES.get(ex, ()):
            continue
        try:
            # ASSUMPTION: SEM_TICK_SIZE is in paise (NSE equities show 5.0000 for a Rs 0.05 tick).
            out.append(InstrumentInfo(ex, r["SEM_TRADING_SYMBOL"].strip().upper(), r["SEM_SMST_SECURITY_ID"],
                                      r["SM_SYMBOL_NAME"], int(float(r["SEM_LOT_UNITS"])),
                                      Decimal(r["SEM_TICK_SIZE"]) / 100))
        except (ValueError, ArithmeticError):
            continue
    return out
