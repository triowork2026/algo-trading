import asyncio
import json
import struct
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.brokers.base import BrokerAuthError, BrokerError
from app.brokers.dhan.feed import DhanMarketFeed, parse_message, subscription_messages
from app.models import Instrument, LatestPrice, MarketCandle, Position, RiskSettings
from app.workers.market_loop import MarketWorker, wanted_instruments

NOW = 1_800_000_000.0


def header(code, seg, sid, size):
    return struct.pack("<BhBi", code, size, seg, sid)



def quote_pkt(sid, ltp, ltt, vol, seg=1):
    body = struct.pack("<fhifiiiffff", ltp, 5, ltt, ltp, vol, 0, 0, ltp, 0.0, ltp, ltp)
    pkt = header(4, seg, sid, 50) + body
    assert len(pkt) == 50
    return pkt


def ticker_pkt(sid, ltp, ltt, seg=1):
    pkt = header(2, seg, sid, 16) + struct.pack("<fi", ltp, ltt)
    assert len(pkt) == 16
    return pkt


def disconnect_pkt(reason):
    pkt = header(50, 1, 0, 10) + struct.pack("<h", reason)
    assert len(pkt) == 10
    return pkt


class FakeWS:
    def __init__(self, messages):
        self.q, self.sent, self.closed = list(messages), [], False

    async def send(self, m): self.sent.append(m)

    async def recv(self):
        if not self.q:
            raise ConnectionError("closed")
        return self.q.pop(0)

    async def close(self): self.closed = True


def feed_with(messages, **kw):
    ws = FakeWS(messages)

    async def connect(url, **_):
        feed.url = url
        return ws
    feed = DhanMarketFeed("1000000001", "tok-secret", {"2885": "NSE_EQ", "500325": "BSE_EQ"}, connect=connect, clock=lambda: NOW, **kw)
    return feed, ws


async def collect(feed):
    out = []
    try:
        async for t in feed.connect_market_stream():
            out.append(t)
    except BrokerError as e:
        return out, e
    return out, None


def test_parse_ticker_quote_and_multi_packet_message():
    pk, left = parse_message(ticker_pkt(2885, 1234.56, 1700000000) + quote_pkt(2885, 1235.5, 1700000001, 900))
    assert left == 0 and [p.code for p in pk] == [2, 4]
    assert pk[0].segment == "NSE_EQ" and pk[0].security_id == "2885" and pk[0].ltp == D("1234.56") and pk[0].ltt == 1700000000
    assert pk[1].ltp == D("1235.5") and pk[1].cum_volume == 900


def test_parse_stops_on_unknown_or_truncated_packets():
    pk, left = parse_message(ticker_pkt(1, 10.0, 5) + header(99, 1, 1, 20) + b"\x00" * 12)
    assert len(pk) == 1 and left == 20
    pk, left = parse_message(quote_pkt(1, 10.0, 5, 1)[:30])
    assert pk == [] and left == 30


def test_subscription_messages_chunk_at_100():
    msgs = subscription_messages(17, [("NSE_EQ", str(i)) for i in range(250)])
    assert [json.loads(m)["InstrumentCount"] for m in msgs] == [100, 100, 50]
    m = json.loads(msgs[0])
    assert m["RequestCode"] == 17 and m["InstrumentList"][0] == {"ExchangeSegment": "NSE_EQ", "SecurityId": "0"}


def test_stream_subscribes_and_converts_cumulative_volume_to_deltas():
    t0 = int(NOW) - 5
    feed, ws = feed_with([quote_pkt(2885, 100.0, t0, 1000), quote_pkt(2885, 100.5, t0 + 1, 1040),
                          quote_pkt(2885, 100.25, t0 + 2, 1040)])
    asyncio.run(feed.subscribe_instruments(["2885"]))
    ticks, err = asyncio.run(collect(feed))
    assert isinstance(err, BrokerError)                      # fake socket closes -> reconnect signal
    assert json.loads(ws.sent[0])["InstrumentList"] == [{"ExchangeSegment": "NSE_EQ", "SecurityId": "2885"}] and ws.closed
    assert [(t.ltp, t.volume) for t in ticks] == [(D("100.0"), 0), (D("100.5"), 40), (D("100.25"), 0)]
    assert ticks[0].ts == datetime.fromtimestamp(t0, timezone.utc)
    assert "tok-secret" in feed.url and "tok-secret" not in repr(feed) and "tok-secret" not in str(err)


def test_future_dated_and_unsubscribed_and_wrong_segment_ticks_are_dropped():
    feed, _ = feed_with([quote_pkt(2885, 100.0, int(NOW) + 7200, 1), quote_pkt(999, 5.0, int(NOW), 1),
                         quote_pkt(2885, 100.0, int(NOW), 1, seg=4), quote_pkt(2885, 101.0, int(NOW) - 1, 5)])
    asyncio.run(feed.subscribe_instruments(["2885"]))
    ticks, _ = asyncio.run(collect(feed))
    assert [t.ltp for t in ticks] == [D("101.0")]
    assert feed.stats["dropped_future"] == 1 and feed.stats["dropped_unsubscribed"] == 2


def test_stale_trade_time_is_kept_not_refreshed():
    feed, _ = feed_with([quote_pkt(2885, 100.0, int(NOW) - 3600, 1)])
    asyncio.run(feed.subscribe_instruments(["2885"]))
    ticks, _ = asyncio.run(collect(feed))
    assert NOW - ticks[0].ts.timestamp() == 3600


@pytest.mark.parametrize("code,exc", [(807, BrokerAuthError), (806, BrokerAuthError), (805, BrokerError)])
def test_server_disconnect_codes(code, exc):
    feed, _ = feed_with([disconnect_pkt(code)])
    asyncio.run(feed.subscribe_instruments(["2885"]))
    _, err = asyncio.run(collect(feed))
    assert isinstance(err, exc) and str(code) in str(err)
    assert (code in (806, 807)) == isinstance(err, BrokerAuthError)


def test_connect_failure_never_leaks_token_and_unknown_token_rejected():
    async def bad(url, **_): raise OSError(f"cannot reach {url}")
    f = DhanMarketFeed("1", "tok-secret", {}, connect=bad)
    _, err = asyncio.run(collect(f))
    assert "tok-secret" not in str(err) and "OSError" in str(err)
    with pytest.raises(BrokerError, match="unknown instrument"):
        asyncio.run(f.subscribe_instruments(["123"]))
    with pytest.raises(BrokerAuthError):
        DhanMarketFeed("", "x")


def test_live_subscribe_unsubscribe_send_requests_on_open_socket():
    feed, ws = feed_with([])
    feed._ws = ws
    feed.segments["1"] = "NSE_EQ"
    asyncio.run(feed.subscribe_instruments(["1"]))
    asyncio.run(feed.unsubscribe_instruments(["1"]))
    assert [json.loads(m)["RequestCode"] for m in ws.sent] == [17, 18]


# ---------------------------------------------------------------- worker + shared price table
def seed(db, user):
    a = Instrument(exchange="NSE", symbol="RELIANCE", broker_token="2885")
    b = Instrument(exchange="NSE", symbol="TCS", broker_token="11536")
    c = Instrument(exchange="BSE", symbol="OTHER", broker_token="500325")
    db.add_all([a, b, c])
    db.add(RiskSettings(user_id=user.id, allowed_instruments=["NSE:RELIANCE", "NSE:NOPE"]))
    db.commit()
    return a, b, c


def test_wanted_instruments_from_allowlist_symbols_and_positions(db, user):
    from app.core.config import Settings
    a, b, c = seed(db, user)
    s = Settings(_env_file=None, feed_symbols="nse:tcs, BSE:OTHER ,NSE:MISSING")
    assert [f"{i.exchange}:{i.symbol}" for i in wanted_instruments(db, s)] == ["BSE:OTHER", "NSE:RELIANCE", "NSE:TCS"]


def test_worker_writes_latest_price_with_exchange_time_and_candles(db, user):
    from app.core.config import Settings
    seed(db, user)
    t0 = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=7)
    feed = DhanMarketFeed("1", "t", {}, connect=None)
    w = MarketWorker(feed, db, Settings(_env_file=None, feed_symbols="NSE:TCS"))
    asyncio.run(w.sync_subscriptions())
    assert feed.segments == {"2885": "NSE_EQ", "11536": "NSE_EQ"} and w.service.subs.tokens == {"2885", "11536"}
    from app.brokers.base import Tick
    w.service.handle_tick(Tick("2885", t0, D("2500.50"), 10))
    assert w.flush_prices() == 1 and w.flush_prices() == 0
    row = db.get(LatestPrice, "2885")
    assert row.price == D("2500.5000") and abs((row.price_ts - t0).total_seconds()) < 1
    from app.execution.prices import DbPriceReader, PriceStore, ChainedPrices
    px, age = DbPriceReader(db).get("2885")
    assert px == D("2500.50") and 6 <= age < 30                         # age counts from the trade time, not from receipt
    assert DbPriceReader(db).get("nope") is None
    mem = PriceStore(); mem.set("2885", D("1"))
    assert ChainedPrices(mem, DbPriceReader(db)).get("2885")[0] == D("1")   # freshest source wins
    # a newer write from the worker is visible to a reader that already loaded the row
    w.service.handle_tick(Tick("2885", datetime.now(timezone.utc), D("2501"), 0)); w.flush_prices()
    assert DbPriceReader(db).get("2885")[0] == D("2501")
    asyncio.run(w.service.subs.unsubscribe("worker", ["11536"]))
    assert w.service.subs.tokens == {"2885"}


def test_execution_uses_worker_prices_so_live_orders_are_not_stale(db, user):
    """End to end: price written by the worker process -> ExecutionService reference price / stale protection."""
    from app.brokers.registry import get_broker
    from app.core.config import Settings
    from app.execution.service import ExecutionService
    a, *_ = seed(db, user)
    svc = ExecutionService(db, get_broker("mock"), settings=Settings(_env_file=None))
    assert svc.prices.get("2885") is None
    now = datetime.now(timezone.utc)
    db.add(LatestPrice(broker_token="2885", price=D("100"), price_ts=now, received_at=now)); db.commit()
    px, age = svc.prices.get("2885")
    assert px == D("100") and age < 5


def test_active_strategies_symbols_are_streamed_automatically(db, user):
    from app.core.config import Settings
    from app.models import Strategy, StrategyVersion
    from tests.test_backtest import close_gt
    a, b, c = seed(db, user)
    s = Strategy(name="x", kind="visual", execution_mode="paper", is_active=True); db.add(s); db.flush()
    cfg = close_gt(100, symbol="TCS")
    v = StrategyVersion(strategy_id=s.id, version=1, config=cfg.model_dump(mode="json"), config_hash="h"); db.add(v); db.flush()
    s.current_version_id = v.id; db.commit()
    assert "NSE:TCS" in [f"{i.exchange}:{i.symbol}" for i in wanted_instruments(db, Settings(_env_file=None))]
    s.paused = True; db.commit()
    assert "NSE:TCS" not in [f"{i.exchange}:{i.symbol}" for i in wanted_instruments(db, Settings(_env_file=None))]
