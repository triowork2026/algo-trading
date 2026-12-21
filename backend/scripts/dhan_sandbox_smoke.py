"""Manual SANDBOX smoke test for the Dhan adapter.  Run from backend/:

    DHAN_CLIENT_ID=... DHAN_ACCESS_TOKEN=... python -m scripts.dhan_sandbox_smoke [--history SYMBOL] [--place SYMBOL]

(or put the values in backend/.env). Uses the sandbox token from cloud.dhanhq.co. Refuses to run against production.
Default is read-only. --place sends ONE 1-share MARKET BUY to the SANDBOX and then looks it up by tag.
Nothing here prints the token."""
import argparse
import asyncio
import uuid

from app.brokers.base import OrderRequest
from app.brokers.base import BrokerError
from app.brokers.registry import get_broker
from app.core.config import get_settings


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--history", metavar="SYMBOL")
    ap.add_argument("--place", metavar="SYMBOL")
    a = ap.parse_args()
    s = get_settings()
    if s.dhan_env != "sandbox":
        raise SystemExit("refusing: DHAN_ENV must be 'sandbox' for this script")
    b = get_broker("dhan", s)
    print("broker:", b)
    await b.authenticate()
    print("authenticate: OK (token valid, client id matches)")
    f = await b.get_funds()
    print("funds:", f)
    print("orders:", len(await b.get_orders()), "positions:", len(await b.get_positions()), "holdings:", len(await b.get_holdings()))
    sym = a.history or a.place
    if sym:
        ins = next((i for i in await b.get_instruments() if i.exchange == "NSE" and i.symbol == sym.upper()), None)
        if ins is None:
            raise SystemExit(f"NSE:{sym} not found in instrument master")
        print("instrument:", ins)
        if a.history:
            from datetime import datetime, timedelta
            from app.market_data.sessions import IST
            end = datetime.now(IST)
            c = await b.get_historical_data(ins.broker_token, "5m", end - timedelta(days=5), end, "NSE")
            print("history 5m candles:", len(c), "first:", c[0].ts if c else None, "(VERIFY: first candle of a day should be 09:15 IST = candle OPEN time)")
        if a.place:
            tag = uuid.uuid4().hex
            oid = await b.place_order(OrderRequest(ins.broker_token, "NSE", "BUY", 1, tag=tag))
            print("placed sandbox order:", oid)
            print("found by tag:", await b.find_order_by_tag(tag), "(None is EXPECTED on the sandbox: its order book/lookup are empty)")
            print("status by id:", await b.get_order_status(oid))
    await b.aclose()


try:
    asyncio.run(main())
except BrokerError as e:
    hint = ("\n(sandbox needs its own token from cloud.dhanhq.co, not a production token)" if "Invalid Token" in str(e) else "")
    raise SystemExit(f"FAILED: {e}{hint}")
