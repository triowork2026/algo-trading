import asyncio
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app.brokers.base import BrokerError, BrokerTimeout, OrderRequest, RawCandle, Tick
from app.brokers.mock.adapter import MockBroker
from app.brokers.registry import get_broker
from app.market_data.candles import CandleAggregator, bucket_bounds, resample
from app.market_data.feed_monitor import FeedMonitor
from app.market_data.service import MarketDataService
from app.market_data.sessions import IST, MarketCalendar

CAL = MarketCalendar({date(2026, 1, 26)})
D = Decimal


def t(h, m, s=0, day=5):
    return datetime(2026, 1, day, h, m, s, tzinfo=IST)


# ---- sessions
def test_calendar():
    assert CAL.is_open(t(9, 15)) and not CAL.is_open(t(9, 14, 59)) and not CAL.is_open(t(15, 30))
    assert not CAL.is_open(t(10, 0, day=3))    # Saturday
    assert not CAL.is_open(t(10, 0, day=26))   # injected holiday
    assert CAL.next_open(t(16, 0, day=2)) == t(9, 15, day=5)  # Fri after close -> Mon


# ---- bucketing
def test_bucket_alignment():
    assert bucket_bounds(t(9, 17), "5m", CAL)[0] == t(9, 15)
    assert bucket_bounds(t(10, 14), "1h", CAL) == (t(9, 15), t(10, 15))
    assert bucket_bounds(t(15, 20), "1h", CAL) == (t(15, 15), t(15, 30))  # clipped to close
    assert bucket_bounds(t(11, 0), "1d", CAL) == (t(9, 15), t(15, 30))


# ---- aggregator
def make_agg(tfs=("1m", "5m")):
    out = []
    return CandleAggregator(tfs, lambda tok, tf, c: out.append((tok, tf, c)), CAL), out


def tick(ts, p, v=1):
    return Tick("A", ts, D(str(p)), v)


def test_ohlcv_and_only_complete_emitted():
    agg, out = make_agg(("1m",))
    agg.on_tick(tick(t(9, 15, 1), 100, 5))
    agg.on_tick(tick(t(9, 15, 30), 103, 2))
    agg.on_tick(tick(t(9, 15, 50), 99, 3))
    assert out == [] and agg.in_progress("A", "1m").complete is False
    agg.on_tick(tick(t(9, 16, 0), 101))
    (_, _, c), = out
    assert (c.open, c.high, c.low, c.close, c.volume, c.complete) == (100, 103, 99, 99, 10, True)


def test_late_and_duplicate_ticks_dropped_no_double_emit():
    agg, out = make_agg(("1m",))
    agg.on_tick(tick(t(9, 15, 1), 100)); agg.on_tick(tick(t(9, 16, 1), 101))
    agg.on_tick(tick(t(9, 15, 59), 150))  # late: belongs to closed candle
    assert agg.dropped_late == 1 and len(out) == 1
    agg.flush(t(9, 17, 0)); agg.flush(t(9, 17, 0))
    assert len(out) == 2  # 09:15 once, 09:16 once


def test_gap_not_filled_and_off_session_dropped():
    agg, out = make_agg(("1m",))
    agg.on_tick(tick(t(9, 15, 1), 100)); agg.on_tick(tick(t(9, 20, 1), 101))
    assert len(out) == 1  # no fabricated candles for 09:16-09:19
    agg.on_tick(tick(t(8, 0), 90)); agg.on_tick(tick(t(15, 31), 90))
    assert agg.dropped_off_session == 2


def test_flush_at_close_emits_last_candle():
    agg, out = make_agg(("15m",))
    agg.on_tick(tick(t(15, 20), 100))
    agg.flush(t(15, 29, 59)); assert out == []
    agg.flush(t(15, 30)); assert len(out) == 1 and out[0][2].end == t(15, 30)


def test_multi_timeframe_consistency():
    agg, out = make_agg(("1m", "5m"))
    for i in range(10):
        agg.on_tick(tick(t(9, 15 + i, 5), 100 + i, 1))
    agg.flush(t(9, 25))
    m1 = [c for _, tf, c in out if tf == "1m"]; m5 = [c for _, tf, c in out if tf == "5m"]
    assert len(m1) == 10 and len(m5) == 2
    assert m5[0].high == max(c.high for c in m1[:5]) and m5[0].volume == 5


# ---- resample (no look-ahead)
def test_resample_excludes_unfinished_bucket_and_duplicates():
    raw = [RawCandle(t(9, 15) + timedelta(minutes=i), D(100 + i), D(101 + i), D(99 + i), D(100 + i), 10)
           for i in range(8)]
    raw.append(raw[0])  # duplicate
    r = resample(raw, "5m", as_of=t(9, 23), cal=CAL)  # 09:20 bucket not finished until 09:25
    assert len(r) == 1 and r[0].volume == 50 and r[0].open == 100 and r[0].close == 104
    assert len(resample(raw, "5m", as_of=t(9, 25), cal=CAL)) == 2


# ---- feed monitor
def test_stale_feed_detection():
    now = [t(10, 0)]
    m = FeedMonitor(CAL, max_tick_age_s=10, clock=lambda: now[0]); m.connected = True
    assert m.is_stale("A")  # never seen
    m.record_tick("A"); assert not m.is_stale("A") and m.status()["healthy"]
    now[0] += timedelta(seconds=11)
    assert m.is_stale("A") and m.status()["stale"] and not m.status()["healthy"]
    now[0] = t(16, 0)
    assert not m.status()["market_open"] and not m.status()["stale"]


# ---- mock broker
def run(c):
    return asyncio.run(c)


def test_mock_requires_auth_and_is_flagged():
    b = MockBroker(); assert b.is_mock
    with pytest.raises(BrokerError):
        run(b.get_funds())
    assert get_broker("upstox").is_mock           # simulated; never talks to Upstox
    with pytest.raises(ValueError):
        get_broker("nonexistent")


def test_mock_order_flow_and_timeout_semantics():
    async def go():
        b = MockBroker(); await b.authenticate()
        req = OrderRequest("1001", "NSE", "BUY", 10, tag="k1")
        oid = await b.place_order(req)
        o = await b.get_order_status(oid)
        assert o.status == "FILLED" and o.tag == "k1"
        assert (await b.get_positions())[0].quantity == 10
        # timeout where broker accepted: caller must find it in the order book by tag
        b.fail_next_place = "timeout_accepted"
        with pytest.raises(BrokerTimeout):
            await b.place_order(OrderRequest("1001", "NSE", "BUY", 5, tag="k2"))
        assert [x.tag for x in await b.get_orders()].count("k2") == 1
        # timeout where request was lost
        b.fail_next_place = "timeout_lost"
        with pytest.raises(BrokerTimeout):
            await b.place_order(OrderRequest("1001", "NSE", "BUY", 5, tag="k3"))
        assert "k3" not in [x.tag for x in await b.get_orders()]
    run(go())


def test_mock_historical_deterministic():
    async def go():
        b = MockBroker(); await b.authenticate()
        a = await b.get_historical_data("1001", "5m", t(9, 15), t(10, 15))
        c = await b.get_historical_data("1001", "5m", t(9, 15), t(10, 15))
        assert a == c and len(a) == 12 and all(x.low <= x.open <= x.high for x in a)
    run(go())


# ---- service: stream -> candles, reconnect
def test_service_builds_candles_from_stream():
    async def go():
        b = MockBroker(); out = []
        svc = MarketDataService(b, CAL, ("1m",), lambda tok, tf, c: out.append(c))
        await svc.subs.subscribe("test", ["1001"])
        task = asyncio.create_task(svc.run())
        for _ in range(200):
            if len(out) >= 2:
                break
            await asyncio.sleep(0.01)
        svc.stop(); task.cancel()
        assert len(out) >= 2 and all(c.complete for c in out)
        assert out[0].start == t(9, 15) and "1001" in svc.ltp
    run(go())


def test_service_reconnects_after_stream_failure():
    async def go():
        b = MockBroker(); calls = {"n": 0}
        orig = b.connect_market_stream

        async def flaky():
            calls["n"] += 1
            if calls["n"] == 1:
                raise ConnectionError("dropped")
            async for x in orig():
                yield x
        b.connect_market_stream = flaky  # type: ignore
        svc = MarketDataService(b, CAL, ("1m",), lambda *a: None)
        await svc.subs.subscribe("test", ["1001"])
        task = asyncio.create_task(svc.run(base_backoff=0.01))
        for _ in range(200):
            if svc.ltp:
                break
            await asyncio.sleep(0.01)
        svc.stop(); task.cancel()
        assert svc.reconnects >= 1 and svc.ltp
    run(go())


def test_subscription_refcount():
    async def go():
        b = MockBroker(); await b.authenticate()
        from app.market_data.subscriptions import SubscriptionManager
        s = SubscriptionManager(b)
        await s.subscribe("a", ["1001"]); await s.subscribe("b", ["1001"])
        await s.unsubscribe("a", ["1001"]); assert "1001" in b._subs
        await s.unsubscribe("b", ["1001"]); assert "1001" not in b._subs
    run(go())


# ---- store
def test_candle_store_idempotent_and_rejects_incomplete(db):
    import dataclasses
    from app.market_data.candles import Candle
    from app.market_data.store import save_candle
    from app.models import Instrument
    ins = Instrument(exchange="NSE", symbol="TESTX", broker_token="9")
    db.add(ins); db.commit()
    c = Candle(t(9, 15), t(9, 16), D(1), D(2), D(1), D(2), 5, True)
    assert save_candle(db, ins.id, "1m", c) is True
    assert save_candle(db, ins.id, "1m", c) is False
    with pytest.raises(ValueError):
        save_candle(db, ins.id, "1m", dataclasses.replace(c, complete=False))
    from sqlalchemy import text
    db.execute(text("DELETE FROM market_candles")); db.execute(text("DELETE FROM instruments")); db.commit()
