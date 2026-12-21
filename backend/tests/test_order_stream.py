import asyncio
import json
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.brokers.base import BrokerAuthError, BrokerError
from app.brokers.dhan import order_stream as os_
from app.brokers.dhan.order_stream import DhanOrderStream, OrderHint, login_message, parse_update
from app.models import Order, OrderEvent, Position
from app.services import heartbeat
from app.workers import execution_loop as el
from tests.test_execution import env, run, submit  # noqa: F401  (fixture + helpers)
from tests.test_ops_api import ac  # noqa: F401

SECRET = "tok-SECRET-123456"


def alert(**data):
    return json.dumps({"Type": "order_alert", "Data": data})


# ------------------------------------------------------------------ parser
def test_parse_valid_update():
    h = parse_update(alert(OrderNo="1234567", CorrelationId="abc_1", SecurityId="1001", Status="TRADED", LegNo=1, Remarks=""))
    assert h == OrderHint("1234567", None, "abc_1", "1001", "TRADED", 1, False)


def test_parse_super_order_leg_and_algo_id():
    h = parse_update(alert(OrderNo="55", AlgoOrdNo="54", SecurityId="1001", Status="TRADED", LegNo=2, Remarks="Super Order"))
    assert h.super_order and h.algo_order_no == "54" and h.leg_no == 2
    assert parse_update(alert(OrderNo="55", AlgoOrdNo="0", LegNo=1)).algo_order_no is None
    assert parse_update(alert(OrderNo="55", AlgoOrdNo="", LegNo=3)).super_order            # leg 3 is a bracket leg


@pytest.mark.parametrize("raw", [
    "not json", "[]", "null", json.dumps({"Type": "other", "Data": {"OrderNo": "1"}}),
    json.dumps({"Type": "order_alert", "Data": "x"}), json.dumps({"Type": "order_alert", "Data": {}}),
    alert(OrderNo="1; DROP TABLE orders"), alert(OrderNo="../../etc"), alert(OrderNo="x" * 65),
    "{" + " " * (os_.MAX_MESSAGE + 1) + "}", b"\xff\xfe", b"{" + b" " * (os_.MAX_MESSAGE + 1),
])
def test_parse_rejects_garbage(raw):
    assert parse_update(raw) is None


def test_odd_ids_are_dropped_but_valid_ones_kept():
    h = parse_update(alert(OrderNo="12", CorrelationId="<script>", SecurityId="1001", LegNo=True, Status=5))
    assert h.order_no == "12" and h.correlation_id is None and h.leg_no is None and h.status is None


def test_login_message_shape():
    m = json.loads(login_message("C1", SECRET))
    assert m == {"LoginReq": {"MsgCode": 42, "ClientId": "C1", "Token": SECRET}, "UserType": "SELF"}


# ------------------------------------------------------------------ stream (fake websocket)
class FakeWS:
    def __init__(self, msgs, end=None):
        self.msgs, self.end, self.sent, self.closed = list(msgs), end or ConnectionError("boom " + SECRET), [], False

    async def send(self, m): self.sent.append(m)

    async def recv(self):
        if self.msgs:
            return self.msgs.pop(0)
        raise self.end

    async def close(self): self.closed = True


def collect(stream):
    async def go():
        out = []
        try:
            async for h in stream.hints():
                out.append(h)
        except BrokerError as e:
            return out, e
    return asyncio.run(go())


def test_stream_logs_in_yields_hints_ignores_noise_and_raises_on_close():
    ws = FakeWS(['{"ack":"ok"}', alert(OrderNo="1", Status="OPEN"), "garbage", alert(OrderNo="2", Status="TRADED")])
    seen = {}

    async def connect(url, **kw):
        seen["url"], seen["kw"] = url, kw
        return ws
    s = DhanOrderStream("C1", SECRET, connect=connect)
    hints, err = collect(s)
    assert [h.order_no for h in hints] == ["1", "2"]
    assert seen["url"] == os_.URL and SECRET not in seen["url"]                      # token never in the URL
    assert json.loads(ws.sent[0])["LoginReq"]["Token"] == SECRET and len(ws.sent) == 1
    assert s.stats["ignored"] == 2 and ws.closed
    assert SECRET not in str(err) and "ConnectionError" in str(err)                   # error carries only the type name
    assert SECRET not in repr(s)


def test_stream_connect_failure_is_a_broker_error_without_details():
    async def connect(url, **kw): raise OSError("dns failure for " + SECRET)
    hints, err = collect(DhanOrderStream("C1", SECRET, connect=connect))
    assert hints == [] and isinstance(err, BrokerError) and SECRET not in str(err)


def test_stream_requires_credentials():
    with pytest.raises(BrokerAuthError):
        DhanOrderStream("", "")


# ------------------------------------------------------------------ apply_hint: hints are never trusted
def open_limit(svc, ins, user, key="h1"):
    o = submit(svc, ins, user, "BUY", 5, order_type="LIMIT", price=D("50"), key=key)   # below market: stays open
    assert o.status in ("SUBMITTED", "OPEN")
    return o


def broker_fills(svc, o):
    info = svc.broker._orders[o.broker_order_id]
    svc.broker._fill(info, D("50"))


def test_hint_by_order_number_resyncs_from_broker(env, db):
    svc, ins, user, *_ = env
    o = open_limit(svc, ins, user)
    broker_fills(svc, o)
    r = run(svc.apply_hint(OrderHint(o.broker_order_id, None, None, "1001", "TRADED", 1, False), user))
    db.refresh(o)
    assert r["matched"] == 1 and r["synced"] == 1 and o.status == "FILLED" and o.filled_quantity == 5
    assert db.scalar(select(Position)).quantity == 5


def test_hint_by_correlation_id_matches(env, db):
    svc, ins, user, *_ = env
    o = open_limit(svc, ins, user, key="corr-key-0001")
    broker_fills(svc, o)
    tag = svc.broker.normalize_tag(o.idempotency_key)
    r = run(svc.apply_hint(OrderHint(None, None, tag, None, "TRADED", 1, False), user))
    db.refresh(o)
    assert r["matched"] == 1 and o.status == "FILLED"


def test_forged_hint_cannot_change_state(env, db):
    """The push claims TRADED, but the broker still says open: local state must follow the broker."""
    svc, ins, user, *_ = env
    o = open_limit(svc, ins, user)
    before = o.status
    run(svc.apply_hint(OrderHint(o.broker_order_id, None, None, "1001", "TRADED", 1, False), user))
    db.refresh(o)
    assert o.status == before and o.filled_quantity == 0
    assert db.scalar(select(Position)) is None


def test_unmatched_hint_only_reconciles_positions(env, db):
    svc, ins, user, *_ = env
    svc.broker._positions["1001"] = (7, D("100"))                                     # position opened in the broker's own app
    r = run(svc.apply_hint(OrderHint("999999", None, None, "1001", "TRADED", 1, False), user))
    assert r["matched"] == 0 and r["positions_checked"]
    assert db.scalar(select(Position)).quantity == 7


def test_non_terminal_hint_for_known_order_skips_position_reconcile(env, db):
    svc, ins, user, *_ = env
    o = open_limit(svc, ins, user)
    r = run(svc.apply_hint(OrderHint(o.broker_order_id, None, None, "1001", "PENDING", 1, False), user))
    assert r["matched"] == 1 and not r["positions_checked"]


def test_unknown_order_is_recovered_by_tag_not_by_pushed_id(env, db):
    svc, ins, user, *_ = env
    svc.broker.fail_next_place = "timeout_lost"
    o = submit(svc, ins, user, key="unk-key-0001")
    assert o.status == "UNKNOWN"
    tag = svc.broker.normalize_tag(o.idempotency_key)
    run(svc.apply_hint(OrderHint("ATTACKER1", None, tag, "1001", "TRADED", 1, False), user))
    db.refresh(o)
    assert o.broker_order_id != "ATTACKER1" and len(run(svc.broker.get_orders())) == 0   # nothing adopted, nothing resent


def test_leg_hint_resyncs_protected_orders_of_that_instrument(env, db):
    svc, ins, user, *_ = env
    o = submit(svc, ins, user, key="br-key-0001", stop_price=D("95"), target_price=D("110"))
    assert o.protection == "active"
    svc.broker.set_price("1001", 110)
    run(svc.broker.get_bracket(o.broker_order_id)) if hasattr(svc.broker, "get_bracket") else None
    r = run(svc.apply_hint(OrderHint("LEG777", o.broker_order_id, None, "1001", "TRADED", 2, True), user))
    assert r["matched"] == 1


def test_broker_error_during_sync_is_logged_not_raised(env, db):
    svc, ins, user, *_ = env
    o = open_limit(svc, ins, user)

    async def boom(*a, **k): raise BrokerError("down")
    svc.broker.get_order_status = boom
    svc.broker.get_orders = boom
    r = run(svc.apply_hint(OrderHint(o.broker_order_id, None, None, "1001", "PENDING", 1, False), user))
    assert r["matched"] == 1 and r["synced"] == 0
    assert db.scalar(select(OrderEvent).where(OrderEvent.order_id == o.id, OrderEvent.event_type == "sync_failed"))


# ------------------------------------------------------------------ worker wiring
class S:
    def __init__(self, **kw):
        self.broker, self.dhan_env, self.live_trading_enabled = "dhan", "production", True
        self.dhan_client_id, self.dhan_access_token = "C1", SECRET
        self.token_store_dir, self.encryption_key = "/nonexistent-token-dir", ""
        self.__dict__.update(kw)


def test_stream_enabled_only_for_production_dhan_with_credentials():
    assert el.stream_disabled_reason(S()) is None
    assert "not a Dhan" in el.stream_disabled_reason(S(broker="mock"))
    assert "production" in el.stream_disabled_reason(S(dhan_env="sandbox"))
    assert "production" in el.stream_disabled_reason(S(live_trading_enabled=False))
    assert "credentials" in el.stream_disabled_reason(S(dhan_access_token=""))


def test_run_stream_reconciles_on_connect_handles_hints_and_reconnects(monkeypatch):
    calls = {"tick": 0, "hints": [], "beats": [], "streams": 0}
    stop = asyncio.Event()

    class Fake:
        async def hints(self):
            calls["streams"] += 1
            if calls["streams"] == 1:
                yield OrderHint("1", None, None, None, "TRADED", 1, False)
                raise BrokerError("order stream closed: ConnectionError")
            stop.set()
            raise BrokerAuthError("bad token")

    async def tick(): calls["tick"] += 1
    async def handle(h): calls["hints"].append(h.order_no)
    async def nosleep(*a): pass
    monkeypatch.setattr(el, "get_settings", lambda: S())
    monkeypatch.setattr(el, "tick", tick)
    monkeypatch.setattr(el, "handle_hint", handle)
    monkeypatch.setattr(el, "_beat_stream", lambda m: calls["beats"].append(m))

    real_wait = asyncio.wait_for

    async def go():
        t = asyncio.create_task(el.run_stream(stop, make_stream=Fake))
        await real_wait(t, 5)
    # shorten the backoff wait: stop is only set during the 2nd connection, so the first wait must be released
    async def fast_wait(aw, timeout):
        return await real_wait(aw, 0.01)
    monkeypatch.setattr(el.asyncio, "wait_for", fast_wait)
    asyncio.run(go())
    assert calls["tick"] == 2 and calls["hints"] == ["1"] and calls["streams"] == 2      # full reconcile after every (re)connect
    assert calls["beats"][0] == "connected" and any(b.startswith("disconnected") for b in calls["beats"])


def test_run_stream_disabled_reports_idle(monkeypatch):
    beats, stop = [], asyncio.Event()
    monkeypatch.setattr(el, "get_settings", lambda: S(broker="mock"))
    monkeypatch.setattr(el, "_beat_stream", lambda m: (beats.append(m), stop.set()))
    asyncio.run(asyncio.wait_for(el.run_stream(stop), 5))
    assert beats and beats[0].startswith("disabled")


# ------------------------------------------------------------------ monitoring alert
def test_status_alerts_when_stream_down_only_for_real_dhan_production(ac, db, monkeypatch):
    from app.core import config
    assert not any("Order update stream" in a for a in ac.get("/api/v1/system/status").json()["alerts"])   # mock: not expected
    monkeypatch.setenv("BROKER", "dhan"); monkeypatch.setenv("DHAN_ENV", "production"); monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
    config.get_settings.cache_clear()
    try:
        alerts = lambda: ac.get("/api/v1/system/status").json()["alerts"]  # noqa: E731
        assert any("never reported" in a and "Order update" in a for a in alerts())
        heartbeat.beat(db, "order_stream", "disconnected: order stream closed")
        assert any("Order update stream disconnected" in a for a in alerts())
        heartbeat.beat(db, "order_stream", "connected")
        assert not any("Order update stream" in a for a in alerts())
    finally:
        monkeypatch.setenv("BROKER", "mock"); monkeypatch.delenv("DHAN_ENV"); monkeypatch.delenv("LIVE_TRADING_ENABLED")
        config.get_settings.cache_clear()
