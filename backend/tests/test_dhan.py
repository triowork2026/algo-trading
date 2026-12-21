"""Dhan adapter tests use httpx.MockTransport only: no network, no real credentials."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import httpx
import pytest

from app.brokers.base import BrokerAuthError, BrokerError, BrokerTimeout, OrderRequest
from app.brokers.dhan.adapter import DhanBroker, parse_scrip_master
from app.brokers.registry import get_broker
from app.core.config import Settings
from app.market_data.sessions import IST

CID, TOKEN = "1000000132", "SECRET-TOKEN-VALUE"


def make(handler, env="sandbox", **kw):
    return DhanBroker(CID, TOKEN, env, transport=httpx.MockTransport(handler), order_interval_s=0, data_interval_s=0, **kw)


def run(c):
    return asyncio.run(c)


def ok(body, code=200):
    return httpx.Response(code, json=body)


FUND = {"dhanClientId": CID, "availabelBalance": 25000.0, "sodLimit": 25000.0, "utilizedAmount": 12.97}


def test_authenticate_verifies_identity_and_uses_token_header():
    seen = {}

    def h(req):
        seen["h"] = req.headers["access-token"]; seen["url"] = str(req.url)
        return ok(FUND)
    b = make(h); run(b.authenticate())
    assert seen["h"] == TOKEN and seen["url"] == "https://sandbox.dhan.co/v2/fundlimit"
    wrong = make(lambda r: ok({**FUND, "dhanClientId": "999"}))
    with pytest.raises(BrokerAuthError, match="different"):
        run(wrong.authenticate())
    with pytest.raises(BrokerAuthError):
        run(make(lambda r: ok({"errorCode": "DH-901", "errorMessage": "bad"}, 401)).authenticate())


def test_token_never_in_repr_or_errors():
    b = make(lambda r: ok({"errorType": "x", "errorCode": "DH-905", "errorMessage": "Input error"}, 400))
    assert TOKEN not in repr(b)
    with pytest.raises(BrokerError) as e:
        run(b.get_funds())
    assert TOKEN not in str(e.value)


def test_production_requires_explicit_permission():
    with pytest.raises(BrokerError, match="disabled"):
        DhanBroker(CID, TOKEN, "production")
    assert make(lambda r: ok(FUND), "production", allow_production=True).base == "https://api.dhan.co/v2"
    s = Settings(_env_file=None, dhan_client_id=CID, dhan_access_token=TOKEN, dhan_env="production", live_trading_enabled=False)
    with pytest.raises(BrokerError):
        get_broker("dhan", s)
    assert get_broker("dhan", Settings(_env_file=None, dhan_client_id=CID, dhan_access_token=TOKEN)).is_sandbox
    with pytest.raises(BrokerAuthError):
        get_broker("dhan", Settings(_env_file=None))  # no credentials


def test_funds_parse():
    f = run(make(lambda r: ok(FUND)).get_funds())
    assert f.available == D("25000.0") and f.used_margin == D("12.97") and f.total == D("25012.97")


def test_place_order_body_and_tag_normalization():
    sent = {}

    def h(req):
        sent["m"], sent["p"], sent["b"] = req.method, req.url.path, json.loads(req.content)
        return ok({"orderId": "112111182198", "orderStatus": "PENDING"})
    b = make(h)
    tag = "a" * 64
    oid = run(b.place_order(OrderRequest("14366", "NSE", "BUY", 5, tag=tag)))
    assert oid == "112111182198" and sent["m"] == "POST" and sent["p"] == "/v2/orders"
    body = sent["b"]
    assert body == {"dhanClientId": CID, "transactionType": "BUY", "exchangeSegment": "NSE_EQ", "productType": "CNC",
                    "orderType": "MARKET", "validity": "DAY", "securityId": "14366", "quantity": 5,
                    "disclosedQuantity": 0, "price": 0, "triggerPrice": 0, "afterMarketOrder": False,
                    "correlationId": "a" * 25}
    run(b.place_order(OrderRequest("500325", "BSE", "SELL", 1, "LIMIT", D("101.5"), "INTRADAY", "k!@ y#")))
    assert sent["b"]["exchangeSegment"] == "BSE_EQ" and sent["b"]["price"] == 101.5 and sent["b"]["correlationId"] == "ky"


@pytest.mark.parametrize("req", [
    OrderRequest("1", "NSE", "BUY", 0), OrderRequest("1", "NYSE", "BUY", 1), OrderRequest("1", "NSE", "HOLD", 1),
    OrderRequest("1", "NSE", "BUY", 1, "LIMIT"), OrderRequest("1", "NSE", "BUY", 1, "STOP_LOSS"),
    OrderRequest("1", "NSE", "BUY", 1, product="MTF")])
def test_invalid_orders_rejected_before_any_http(req):
    def h(r):
        raise AssertionError("no HTTP call expected")
    with pytest.raises(BrokerError):
        run(make(h).place_order(req))


def test_write_failures_are_timeouts_unknown_outcome_but_400_is_definitive():
    def boom(req): raise httpx.ReadTimeout("slow")
    with pytest.raises(BrokerTimeout):
        run(make(boom).place_order(OrderRequest("1", "NSE", "BUY", 1)))
    with pytest.raises(BrokerTimeout):
        run(make(lambda r: httpx.Response(500, text="oops")).place_order(OrderRequest("1", "NSE", "BUY", 1)))
    with pytest.raises(BrokerTimeout):
        run(make(lambda r: httpx.Response(200, text="not json")).place_order(OrderRequest("1", "NSE", "BUY", 1)))
    with pytest.raises(BrokerTimeout):
        run(make(lambda r: ok({"orderStatus": "PENDING"})).place_order(OrderRequest("1", "NSE", "BUY", 1)))
    with pytest.raises(BrokerError) as e:
        run(make(lambda r: ok({"errorCode": "DH-906", "errorMessage": "Order error"}, 400)).place_order(OrderRequest("1", "NSE", "BUY", 1)))
    assert not isinstance(e.value, BrokerTimeout)
    with pytest.raises(BrokerError) as e:  # read timeouts are plain errors
        run(make(boom).get_orders())
    assert not isinstance(e.value, BrokerTimeout)
    with pytest.raises(BrokerError):
        run(make(lambda r: ok({"orderId": "1", "orderStatus": "REJECTED"})).place_order(OrderRequest("1", "NSE", "BUY", 1)))


ORDER = {"dhanClientId": CID, "orderId": "1", "correlationId": "mytag", "orderStatus": "PART_TRADED",
         "transactionType": "BUY", "orderType": "LIMIT", "validity": "DAY", "securityId": "14366",
         "quantity": 10, "filledQty": 4, "averageTradedPrice": 55.25}


def test_order_status_mapping_and_fills():
    from app.brokers.dhan.adapter import parse_order
    o = parse_order(ORDER)
    assert (o.status, o.filled_quantity, o.avg_price, o.tag, o.broker_token) == ("PARTIAL", 4, D("55.25"), "mytag", "14366")
    for src, want in [("TRANSIT", "OPEN"), ("PENDING", "OPEN"), ("TRADED", "FILLED"), ("REJECTED", "REJECTED"),
                      ("CANCELLED", "CANCELLED"), ("EXPIRED", "CANCELLED"), ("WHAT", "UNKNOWN")]:
        assert parse_order({**ORDER, "orderStatus": src}).status == want


def test_find_order_by_tag_after_timeout_scenario():
    book = [{**ORDER, "orderId": "7", "correlationId": "x" * 25, "orderStatus": "TRADED", "filledQty": 10}]
    b = make(lambda r: ok(book))
    found = run(b.find_order_by_tag("x" * 64))  # long idempotency key normalizes to 25 chars, as when placing
    assert found and found.broker_order_id == "7" and found.status == "FILLED"
    assert run(make(lambda r: ok([])).find_order_by_tag("nope")) is None


def test_modify_fetches_required_fields_then_puts_and_cancel_deletes():
    calls = []

    def h(req):
        calls.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        return ok(ORDER if req.method == "GET" else {"orderId": "1", "orderStatus": "PENDING"})
    b = make(h)
    run(b.modify_order("1", quantity=8, price=D("56")))
    assert calls[1] == ("PUT", "/v2/orders/1", {"dhanClientId": CID, "orderId": "1", "orderType": "LIMIT",
                                                "validity": "DAY", "quantity": 8, "price": 56.0})
    run(b.cancel_order("1"))
    assert calls[2][:2] == ("DELETE", "/v2/orders/1")


def test_positions_and_holdings():
    pos = [{"securityId": "14366", "netQty": 10, "buyAvg": 55.5, "positionType": "LONG"},
           {"securityId": "2", "netQty": 0, "positionType": "CLOSED"}]
    hold = [{"securityId": "5", "totalQty": 3, "avgCostPrice": 100.0}, {"securityId": "6", "totalQty": 0}]
    b = make(lambda r: ok(pos if r.url.path.endswith("positions") else hold))
    p = run(b.get_positions()); h = run(b.get_holdings())
    assert [(x.broker_token, x.quantity, x.avg_price) for x in p] == [("14366", 10, D("55.5"))]
    assert [(x.broker_token, x.quantity) for x in h] == [("5", 3)]


def epoch(y, mo, d, hh, mm):
    return int(datetime(y, mo, d, hh, mm, tzinfo=IST).timestamp())


def hist(ts_list):
    n = len(ts_list)
    return {"open": [100.0] * n, "high": [101.0] * n, "low": [99.0] * n, "close": [100.5] * n, "volume": [10] * n,
            "timestamp": ts_list, "open_interest": [0] * n}


def test_intraday_history_mapping_chunking_and_filter():
    reqs = []

    def h(req):
        b = json.loads(req.content); reqs.append(b)
        return ok(hist([epoch(2026, 1, 5, 9, 15), epoch(2026, 1, 5, 9, 16)]))
    b = make(h)
    s = datetime(2026, 1, 5, 9, 15, tzinfo=IST)
    out = run(b.get_historical_data("14366", "5m", s, s + timedelta(days=200)))
    assert len(reqs) == 3 and all(r["interval"] == "5" and r["exchangeSegment"] == "NSE_EQ" and r["instrument"] == "EQUITY" for r in reqs)
    assert reqs[0]["fromDate"] == "2026-01-05" and reqs[0]["toDate"] == "2026-04-05"  # 90-day chunk + 1 safety day
    assert len(out) == 2 and out[0].ts == s and out[0].open == D("100.0")  # duplicates across chunks collapse
    with pytest.raises(BrokerError, match="derive"):
        run(b.get_historical_data("14366", "3m", s, s + timedelta(days=1)))


def test_history_fails_loudly_on_unexpected_epoch_base():
    old_epoch = int(datetime(1980, 1, 1, tzinfo=timezone.utc).timestamp()) + 1_000_000_000  # 1980-based => 2011-ish
    b = make(lambda r: ok(hist([old_epoch])))
    s = datetime(2026, 1, 5, 9, 15, tzinfo=IST)
    with pytest.raises(BrokerError, match="epoch"):
        run(b.get_historical_data("1", "1m", s, s + timedelta(hours=1)))


def test_daily_history_anchored_at_session_open():
    reqs = []

    def h(req):
        reqs.append((req.url.path, json.loads(req.content)))
        return ok(hist([epoch(2026, 1, 5, 0, 0)]))
    s = datetime(2026, 1, 5, 9, 15, tzinfo=IST)
    out = run(make(h).get_historical_data("1", "1d", s, s + timedelta(days=1)))
    assert reqs[0][0] == "/v2/charts/historical" and reqs[0][1]["expiryCode"] == 0
    assert out[0].ts == datetime(2026, 1, 5, 9, 15, tzinfo=IST)



CSV = """SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_INSTRUMENT_NAME,SEM_EXPIRY_CODE,SEM_TRADING_SYMBOL,SEM_LOT_UNITS,SEM_CUSTOM_SYMBOL,SEM_EXPIRY_DATE,SEM_STRIKE_PRICE,SEM_OPTION_TYPE,SEM_TICK_SIZE,SEM_EXPIRY_FLAG,SEM_EXCH_INSTRUMENT_TYPE,SEM_SERIES,SM_SYMBOL_NAME
NSE,E,100,EQUITY,0,ARE&M,1.0,Amara Raja,,,,5.0000,NA,ES,EQ,AMARA RAJA ENERGY MOB LTD
NSE,E,1000,EQUITY,0,656MH32,100.0,SDL MH,,,,1.0000,NA,DBT,SG,SDL MH 6.56% 2032
BSE,E,200072,EQUITY,0,MCL,1.0,M Tek,,,,1.0000,NA,ES,B,M TEK COPPER LIMITED
BSE,E,200105,EQUITY,0,RKEC,1.0,RKEC,,,,1.0000,NA,ES,NS,RKEC PROJECTS LIMITED
BSE,C,1026077,FUTCUR,0,USDINR-28Aug2024-FUT,1.0,x,2024-08-28 14:30:00,-0.01,XX,0.2500,M,FUTCUR,,USDINR
"""


def test_scrip_master_parsing_filters_to_cash_equity():
    ins = parse_scrip_master(CSV)
    assert [(i.exchange, i.symbol, i.broker_token, i.tick_size) for i in ins] == [
        ("NSE", "ARE&M", "100", D("0.05")), ("BSE", "MCL", "200072", D("0.01"))]
    with pytest.raises(BrokerError, match="unexpected instrument master"):
        parse_scrip_master("A,B\n1,2\n")


def test_get_instruments_downloads_once_and_caches():
    n = {"c": 0}

    def h(req):
        n["c"] += 1
        assert "images.dhan.co" in str(req.url) and "access-token" not in req.headers  # token not sent to the CSV host
        return httpx.Response(200, text=CSV)
    b = make(h)
    assert len(run(b.get_instruments())) == 2 and len(run(b.get_instruments())) == 2 and n["c"] == 1


def test_stream_not_implemented_yet():
    with pytest.raises(NotImplementedError):
        make(lambda r: ok({})).connect_market_stream()


def test_find_by_tag_falls_back_to_external_lookup_and_treats_404_as_not_seen():
    def h(req):
        if req.url.path.endswith("/orders"):
            return ok([])  # empty book (as on the sandbox)
        if "/orders/external/" in req.url.path:
            return ok([{**ORDER, "orderId": "9", "correlationId": "k" * 25}])
        raise AssertionError(req.url.path)
    found = run(make(h).find_order_by_tag("k" * 64))
    assert found and found.broker_order_id == "9"
    def h404(req):
        return ok([]) if req.url.path.endswith("/orders") else httpx.Response(404, json={"errorCode": "DH-906", "errorMessage": "x"})
    assert run(make(h404).find_order_by_tag("zzz")) is None
    def h401(req):
        return ok([]) if req.url.path.endswith("/orders") else httpx.Response(401, json={"errorCode": "DH-901"})
    with pytest.raises(BrokerAuthError):
        run(make(h401).find_order_by_tag("zzz"))
