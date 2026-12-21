import asyncio
import json
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import select

from app.brokers.base import BrokerError, BrokerTimeout, LegInfo, OrderRequest
from app.brokers.dhan.adapter import DhanBroker
from app.core.config import Settings
from app.execution import protection as prot
from app.execution.service import ExecutionBlocked
from app.models import Order, Position, SystemEvent, Trade
from tests.test_execution import env, run, submit  # noqa: F401  (fixture + helpers)


def bracket(svc, ins, user, key="b1", qty=10, stop="95", target="110", **kw):
    return submit(svc, ins, user, key=key, qty=qty, stop_price=D(stop), target_price=D(target), **kw)


# ------------------------------------------------------------------ pure helpers
def test_validate_and_price_helpers():
    assert prot.validate_protection("BUY", D(100), D(95), D(110)) == []
    assert prot.validate_protection("BUY", D(100), None, None) == []
    assert prot.validate_protection("BUY", D(100), D(95), None)                       # both required
    assert prot.validate_protection("SELL", D(100), D(95), D(110))                    # long-only
    assert prot.validate_protection("BUY", D(100), D(101), D(110))                    # stop above entry
    assert prot.validate_protection("BUY", D(100), D(95), D(99))                      # target below entry
    assert prot.validate_protection("BUY", D(100), D(99.95), D(110))                  # stop too close (<0.1%)
    assert prot.protection_prices(D(100), 5, 10, D("0.05")) == (D("95.00"), D("110.00"))
    assert prot.quantize(D("95.03"), D("0.05")) == D("95.05")
    assert prot.marketable_limit(D(100), D("0.05"), 0.3) == D("100.30")


def test_brackets_supported_by_environment():
    assert prot.brackets_supported(Settings(_env_file=None, broker="mock"))
    assert prot.brackets_supported(Settings(_env_file=None, broker="zerodha"))
    assert not prot.brackets_supported(Settings(_env_file=None, broker="dhan", dhan_env="sandbox"))
    assert prot.brackets_supported(Settings(_env_file=None, broker="dhan", dhan_env="production"))


# ------------------------------------------------------------------ mock broker bracket semantics
def test_mock_bracket_stop_target_and_oco():
    from app.brokers.mock.adapter import MockBroker
    b = MockBroker(); run(b.authenticate())
    oid = run(b.place_bracket(OrderRequest("1001", "NSE", "BUY", 10, "LIMIT", D("101"), tag="t"), D(95), D(110)))
    br = run(b.get_bracket(oid))
    assert br.entry.status == "FILLED" and {l.name: l.status for l in br.legs} == {"TARGET_LEG": "OPEN", "STOP_LOSS_LEG": "OPEN"}
    b.set_price("1001", 94)                                       # stop triggers, target is cancelled (OCO)
    br = run(b.get_bracket(oid))
    st = {l.name: l for l in br.legs}
    assert st["STOP_LOSS_LEG"].status == "FILLED" and st["STOP_LOSS_LEG"].avg_price == D("94") and st["TARGET_LEG"].status == "CANCELLED"
    assert run(b.get_positions()) == []
    with pytest.raises(BrokerError):
        run(b.place_bracket(OrderRequest("1001", "NSE", "BUY", 1, "LIMIT", D("101")), D(120), D(110)))


# ------------------------------------------------------------------ execution service
def test_bracket_entry_is_a_marketable_limit_with_protection_active(env, db):
    svc, ins, user, *_ = env
    o = bracket(svc, ins, user)
    assert o.status == "FILLED" and o.order_type == "LIMIT" and o.price == D("100.30")      # ltp 100 + 0.3% buffer
    assert o.protection == "active" and o.stop_price == D("95.00") and o.target_price == D("110.00")
    assert set(o.legs) == {"TARGET_LEG", "STOP_LOSS_LEG"} and all(v["status"] == "OPEN" for v in o.legs.values())
    assert db.scalar(select(Position)).quantity == 10


def test_stop_hit_records_a_sell_trade_and_closes_position(env, db):
    svc, ins, user, *_ = env
    o = bracket(svc, ins, user)
    svc.broker.set_price("1001", 94)
    run(svc.sync_order(o))
    assert o.protection == "stop_hit"
    pos = db.scalar(select(Position))
    assert pos.quantity == 0 and pos.realized_pnl < 0
    sell = db.scalars(select(Trade).where(Trade.side == "SELL")).one()
    assert sell.quantity == 10 and sell.price == D("94") and not sell.price_estimated      # mock reports the fill price
    run(svc.sync_order(o))                                                                   # idempotent: no second sell
    assert len(db.scalars(select(Trade).where(Trade.side == "SELL")).all()) == 1


def test_target_hit(env, db):
    svc, ins, user, *_ = env
    o = bracket(svc, ins, user)
    svc.broker.set_price("1001", 111)
    run(svc.sync_order(o))
    assert o.protection == "target_hit" and db.scalar(select(Position)).realized_pnl > 0


def test_unsupported_broker_sends_nothing_and_says_why(env, db):
    svc, ins, user, *_ = env
    svc.broker.supports_brackets = False
    with pytest.raises(ExecutionBlocked) as e:
        bracket(svc, ins, user)
    assert e.value.codes == ["NO_BRACKET_SUPPORT"] and run(svc.broker.get_orders()) == []
    assert db.scalar(select(Order)) is None


@pytest.mark.parametrize("stop,target", [("101", "110"), ("95", "99")])
def test_bad_protection_levels_are_blocked_before_the_broker(env, db, stop, target):
    svc, ins, user, *_ = env
    with pytest.raises(ExecutionBlocked) as e:
        bracket(svc, ins, user, stop=stop, target=target)
    assert e.value.codes == ["BAD_PROTECTION"] and run(svc.broker.get_orders()) == []


def test_missing_price_blocks_bracket_market_entry(env, db):
    svc, ins, user, rs, store = env
    store._p.clear()
    with pytest.raises(ExecutionBlocked) as e:
        bracket(svc, ins, user)
    assert e.value.codes == ["NO_PRICE"]


def test_risk_engine_still_applies_to_protected_orders(env, db):
    svc, ins, user, *_ = env
    with pytest.raises(ExecutionBlocked) as e:
        bracket(svc, ins, user, qty=5000)
    assert e.value.stage == "risk" and run(svc.broker.get_orders()) == []


def test_exit_cancels_legs_first_then_sells(env, db):
    svc, ins, user, *_ = env
    o = bracket(svc, ins, user)
    sell = submit(svc, ins, user, side="SELL", key="x1")
    assert sell.status == "FILLED" and o.protection == "cancelled"
    assert all(v["status"] in ("CANCELLED",) for v in o.legs.values())
    assert db.scalar(select(Position)).quantity == 0


def test_exit_is_blocked_and_not_sent_if_a_leg_cannot_be_cancelled(env, db):
    svc, ins, user, *_ = env

    async def boom(oid, leg):
        raise BrokerTimeout("timeout")
    o = bracket(svc, ins, user)
    svc.broker.cancel_bracket_leg = boom
    with pytest.raises(ExecutionBlocked) as e:
        submit(svc, ins, user, side="SELL", key="x2")
    assert e.value.codes == ["CANCEL_UNCERTAIN"]
    assert db.scalar(select(Position)).quantity == 10 and o.protection == "active"
    assert db.scalars(select(Order).where(Order.idempotency_key == "x2")).one().status == "CANCELLED"   # never sent
    assert len(run(svc.broker.get_orders())) == 1   # only the entry: no SELL was sent


def test_failed_exit_after_legs_cancelled_flags_unprotected(env, db):
    svc, ins, user, *_ = env
    o = bracket(svc, ins, user)
    svc.broker.fail_next_place = "reject"
    sell = submit(svc, ins, user, side="SELL", key="x3")
    assert sell.status == "REJECTED" and o.protection == "unprotected"
    assert db.scalar(select(SystemEvent).where(SystemEvent.message.like("UNPROTECTED%"))) is not None
    assert db.scalar(select(Position)).quantity == 10


def test_legs_cancelled_at_the_broker_are_detected_as_unprotected(env, db):
    svc, ins, user, *_ = env
    o = bracket(svc, ins, user)
    for leg in ("TARGET_LEG", "STOP_LOSS_LEG"):
        run(svc.broker.cancel_bracket_leg(o.broker_order_id, leg))       # someone cancelled them in the broker app
    run(svc.sync_order(o))
    assert o.protection == "unprotected"
    n = len(db.scalars(select(SystemEvent).where(SystemEvent.message.like("UNPROTECTED%"))).all())
    run(svc.sync_order(o))
    assert len(db.scalars(select(SystemEvent).where(SystemEvent.message.like("UNPROTECTED%"))).all()) == n   # no alert spam


def test_reconcile_keeps_syncing_filled_protected_orders(env, db):
    svc, ins, user, *_ = env
    o = bracket(svc, ins, user)
    assert o.status == "FILLED"
    svc.broker.set_price("1001", 111)
    assert run(svc.reconcile_orders())["synced"] == 1
    assert o.protection == "target_hit"
    assert run(svc.reconcile_orders())["synced"] == 0                    # finished: no longer polled


def test_timeout_on_bracket_entry_is_never_resent(env, db):
    svc, ins, user, *_ = env
    svc.broker.fail_next_place = "timeout_lost"
    o = bracket(svc, ins, user)
    assert o.status == "UNKNOWN" and run(svc.broker.get_orders()) == []


def test_preview_reports_protection_problems(env, db):
    svc, ins, user, *_ = env
    acc = run(svc.ensure_account(user))
    ok = svc.preview(user, acc, ins, "BUY", 10, None, "p1", "manual", D(95), D(110))
    assert ok["can_submit"] and ok["protection_problems"] == []
    bad = svc.preview(user, acc, ins, "BUY", 10, None, "p2", "manual", D(101), D(110))
    assert not bad["can_submit"] and bad["protection_problems"]
    svc.broker.supports_brackets = False
    assert not svc.preview(user, acc, ins, "BUY", 10, None, "p3", "manual", D(95), D(110))["can_submit"]


# ------------------------------------------------------------------ Dhan Super Order adapter (from docs, mocked transport)
def dhan(handler, env="production"):
    return DhanBroker("1000000001", "tok", env, allow_production=True, transport=httpx.MockTransport(handler), data_interval_s=0, order_interval_s=0)


SUPER_ROW = {"orderId": "112", "correlationId": "b1", "orderStatus": "TRADED", "transactionType": "BUY", "securityId": "14366",
             "quantity": 10, "filledQty": 10, "averageTradedPrice": 13.0, "legDetails": [
                 {"legName": "TARGET_LEG", "orderStatus": "PENDING", "quantity": 10, "remainingQuantity": 10, "price": 14.0, "triggerPrice": 0.0},
                 {"legName": "STOP_LOSS_LEG", "orderStatus": "TRADED", "quantity": 10, "remainingQuantity": 0, "price": 0.0, "triggerPrice": 12.5}]}


def test_dhan_place_bracket_request_matches_docs():
    seen = {}

    def h(req):
        seen.update(path=req.url.path, method=req.method, body=json.loads(req.content))
        return httpx.Response(200, json={"orderId": "112", "orderStatus": "PENDING"})
    b = dhan(h)
    oid = run(b.place_bracket(OrderRequest("14366", "NSE", "BUY", 10, "LIMIT", D("13.00"), tag="b1"), D("12.50"), D("14.00")))
    assert oid == "112" and seen["method"] == "POST" and seen["path"].endswith("/super/orders")
    assert seen["body"] == {"dhanClientId": "1000000001", "transactionType": "BUY", "exchangeSegment": "NSE_EQ", "productType": "CNC",
                            "orderType": "LIMIT", "securityId": "14366", "quantity": 10, "price": 13.0, "targetPrice": 14.0,
                            "stopLossPrice": 12.5, "trailingJump": 0, "correlationId": "b1"}


def test_dhan_bracket_guards():
    b = dhan(lambda r: httpx.Response(200, json={"orderId": "1"}))
    for req, stop, tgt in [(OrderRequest("1", "NSE", "SELL", 1, "LIMIT", D(13)), D(12), D(14)),
                           (OrderRequest("1", "NSE", "BUY", 1, "MARKET"), D(12), D(14)),
                           (OrderRequest("1", "NSE", "BUY", 1, "LIMIT", D(13)), D(14), D(15))]:
        with pytest.raises(BrokerError):
            run(b.place_bracket(req, stop, tgt))
    sb = DhanBroker("1", "t", "sandbox", transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    assert not sb.supports_brackets and b.supports_brackets
    with pytest.raises(BrokerError, match="sandbox"):
        run(sb.place_bracket(OrderRequest("1", "NSE", "BUY", 1, "LIMIT", D(13)), D(12), D(14)))


def test_dhan_response_without_order_id_is_unknown_outcome():
    b = dhan(lambda r: httpx.Response(200, json={"orderStatus": "PENDING"}))
    with pytest.raises(BrokerTimeout):
        run(b.place_bracket(OrderRequest("1", "NSE", "BUY", 1, "LIMIT", D(13)), D(12), D(14)))


def test_dhan_get_bracket_parses_legs_and_has_no_fill_price():
    b = dhan(lambda r: httpx.Response(200, json=[{**SUPER_ROW, "orderId": "999"}, SUPER_ROW]))
    br = run(b.get_bracket("112"))
    assert br.entry.status == "FILLED" and br.entry.filled_quantity == 10 and br.entry.avg_price == D("13.0")
    legs = {l.name: l for l in br.legs}
    assert legs["TARGET_LEG"].status == "OPEN" and legs["TARGET_LEG"].price == D("14.0")
    assert legs["STOP_LOSS_LEG"].status == "FILLED" and legs["STOP_LOSS_LEG"].filled_quantity == 10
    assert legs["STOP_LOSS_LEG"].trigger_price == D("12.5") and legs["STOP_LOSS_LEG"].avg_price is None
    with pytest.raises(BrokerError, match="not found"):
        run(dhan(lambda r: httpx.Response(200, json=[])).get_bracket("1"))


def test_dhan_closed_entry_status_and_unknown_leg_status_are_not_guessed():
    row = {**SUPER_ROW, "orderStatus": "CLOSED", "filledQty": 4}
    row["legDetails"] = [{"legName": "TARGET_LEG", "orderStatus": "WEIRD", "quantity": 10, "remainingQuantity": 10}]
    br = run(dhan(lambda r: httpx.Response(200, json=[row])).get_bracket("112"))
    assert br.entry.status == "UNKNOWN" and br.legs[0].status == "UNKNOWN"


def test_dhan_cancel_leg_path():
    seen = {}

    def h(req):
        seen.update(m=req.method, p=req.url.path)
        return httpx.Response(202, json={"orderId": "112", "orderStatus": "CANCELLED"})
    run(dhan(h).cancel_bracket_leg("112", "TARGET_LEG"))
    assert seen["m"] == "DELETE" and seen["p"].endswith("/super/orders/112/TARGET_LEG")
    with pytest.raises(BrokerError):
        run(dhan(h).cancel_bracket_leg("112", "BOGUS"))


def test_dhan_leg_fill_without_price_is_recorded_as_estimate(env, db):
    """Dhan's legDetails has no fill price: the SELL trade is recorded at the leg level and flagged as estimated."""
    svc, ins, user, *_ = env
    o = bracket(svc, ins, user)
    legs = [LegInfo("TARGET_LEG", "CANCELLED", 10, 10, D("110"), None), LegInfo("STOP_LOSS_LEG", "FILLED", 10, 0, None, D("95"), None)]
    svc._apply_legs(o, legs)
    db.commit()
    t = db.scalars(select(Trade).where(Trade.side == "SELL")).one()
    assert t.price == D("95") and t.price_estimated and o.protection == "stop_hit"
