import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest
from sqlalchemy import select, text

from app.brokers.base import BrokerError, BrokerTimeout, OrderInfo
from app.brokers.mock.adapter import MockBroker
from app.core.config import Settings
from app.execution import compliance
from app.execution.prices import PriceStore
from app.execution.service import ExecutionBlocked, ExecutionService
from app.market_data.sessions import IST, MarketCalendar
from app.models import Instrument, Order, OrderEvent, Position, RiskSettings, SystemEvent, Trade

NOW = datetime(2026, 1, 5, 11, 0, tzinfo=IST)  # Monday, inside the session


def run(c):
    return asyncio.run(c)


@pytest.fixture
def env(db, user):
    ins = Instrument(exchange="NSE", symbol="DEMOA", broker_token="1001")
    db.add(ins)
    rs = RiskSettings(user_id=user.id, max_capital=D(1000000), max_order_value=D(100000), max_daily_loss=D(50000),
                      max_open_positions=5, max_quantity=1000, max_exposure=D(1000000), compliance={})
    db.add(rs)
    db.commit()
    broker = MockBroker()
    run(broker.authenticate())
    store = PriceStore()
    store.set("1001", D("100"))
    svc = ExecutionService(db, broker, settings=Settings(_env_file=None), price_store=store, clock=lambda: NOW)
    yield svc, ins, user, rs, store
    for t in ("order_events", "execution_logs", "trades", "positions", "orders", "trade_signals"):
        db.execute(text(f"DELETE FROM {t}"))
    for t in ("risk_settings", "broker_accounts", "instruments", "system_events"):
        db.execute(text(f"DELETE FROM {t}"))
    db.commit()


def submit(svc, ins, user, side="BUY", qty=10, key="k1", **kw):
    return run(svc.submit(user, ins, side, qty, key=key, source=kw.pop("source", "manual"), **kw))


def test_buy_fill_updates_position_trade_and_is_idempotent(env, db):
    svc, ins, user, *_ = env
    o = submit(svc, ins, user)
    assert o.status == "FILLED" and o.filled_quantity == 10 and o.broker_order_id
    pos = db.scalar(select(Position))
    assert pos.quantity == 10 and pos.avg_price > 0
    assert db.scalar(select(Trade).where(Trade.order_id == o.id)).side == "BUY"
    again = submit(svc, ins, user)                       # same key -> same order, no second broker order
    assert again.id == o.id and len(run(svc.broker.get_orders())) == 1


def test_sell_realizes_pnl_and_closes_position(env, db):
    svc, ins, user, *_ = env
    submit(svc, ins, user, key="b")
    svc.broker._prices["1001"] = 110.0
    svc.prices.set("1001", D("110"))
    import app.risk.engine  # noqa
    o = submit(svc, ins, user, "SELL", 10, key="s")
    assert o.status == "FILLED"
    pos = db.scalar(select(Position))
    assert pos.quantity == 0 and pos.realized_pnl > 0
    assert db.scalar(select(Trade).where(Trade.side == "SELL")).realized_pnl == pos.realized_pnl


def test_risk_blocks_before_broker(env, db):
    svc, ins, user, rs, store = env
    with pytest.raises(ExecutionBlocked) as e:
        submit(svc, ins, user, qty=5000, key="big")
    assert e.value.stage == "risk" and "QTY_LIMIT" in e.value.codes
    assert run(svc.broker.get_orders()) == [] and db.scalar(select(Order)) is None
    store._p.clear()                                      # no price => stale => blocked (fail closed)
    with pytest.raises(ExecutionBlocked) as e:
        submit(svc, ins, user, key="nop")
    assert "STALE_PRICE" in e.value.codes
    with pytest.raises(ExecutionBlocked) as e:            # no shorting
        submit(svc, ins, user, "SELL", 1, key="sh")
    assert "SHORT_SELL" in e.value.codes


def test_kill_switch_blocks_buys_not_sells(env, db):
    svc, ins, user, rs, _ = env
    submit(svc, ins, user, key="b")
    rs.kill_switch = True; db.commit()
    with pytest.raises(ExecutionBlocked) as e:
        submit(svc, ins, user, key="b2")
    assert "KILL_SWITCH" in e.value.codes
    assert submit(svc, ins, user, "SELL", 10, key="exit").status == "FILLED"   # exits still allowed


def test_production_target_blocked_by_compliance_gate(env, db):
    svc, ins, user, rs, _ = env
    svc.target = "production"
    svc.settings = Settings(_env_file=None, live_trading_enabled=True)
    with pytest.raises(ExecutionBlocked) as e:
        submit(svc, ins, user, key="p1")
    assert e.value.stage == "compliance" and run(svc.broker.get_orders()) == []
    rs.compliance = {"static_ip_registered": True, "operator_acknowledged": True}; db.commit()
    assert submit(svc, ins, user, qty=11, key="p2").status == "FILLED"             # manual ok
    with pytest.raises(ExecutionBlocked):                                           # auto needs more
        submit(svc, ins, user, key="p3", source="auto")
    rs.compliance = {**rs.compliance, "broker_written_confirmation": True, "confirmation_reference": "MAIL-1",
                     "algo_registration_status": "not_required"}; db.commit()
    assert submit(svc, ins, user, qty=12, key="p4", source="auto").status == "FILLED"
    svc.settings = Settings(_env_file=None, live_trading_enabled=False)             # env switch off beats everything
    with pytest.raises(ExecutionBlocked):
        submit(svc, ins, user, key="p5")


# ---- timeouts: never blind retry
def test_timeout_accepted_is_recovered_by_tag_without_resubmitting(env, db):
    svc, ins, user, *_ = env
    svc.broker.fail_next_place = "timeout_accepted"
    o = submit(svc, ins, user, key="t1")
    assert o.status == "FILLED" and o.broker_order_id                               # found via order book by tag
    assert len(run(svc.broker.get_orders())) == 1                                   # exactly one broker order
    kinds = [e.event_type for e in db.scalars(select(OrderEvent).where(OrderEvent.order_id == o.id))]
    assert "submit_timeout" in kinds and "recovered_by_tag" in kinds


def test_timeout_lost_stays_unknown_and_is_not_resubmitted(env, db):
    svc, ins, user, *_ = env
    svc.broker.fail_next_place = "timeout_lost"
    o = submit(svc, ins, user, key="t2")
    assert o.status == "UNKNOWN" and o.broker_order_id is None
    assert run(svc.broker.get_orders()) == []
    assert db.scalar(select(SystemEvent).where(SystemEvent.component == "execution")) is not None
    # same key again: returns the UNKNOWN order, does NOT place anything
    assert submit(svc, ins, user, key="t2").status == "UNKNOWN" and run(svc.broker.get_orders()) == []
    # reconciliation loop also must not resubmit
    run(svc.reconcile_orders())
    assert run(svc.broker.get_orders()) == []
    # operator resolves after checking the broker console
    res = svc.resolve_unknown(user, o, "not_placed")
    assert res.status == "CANCELLED"
    with pytest.raises(ExecutionBlocked):
        svc.resolve_unknown(user, o, "not_placed")


def test_operator_can_link_unknown_order_to_real_broker_order(env, db):
    svc, ins, user, *_ = env
    svc.broker.fail_next_place = "timeout_lost"
    o = submit(svc, ins, user, key="t3")
    from app.brokers.base import OrderRequest
    real = run(svc.broker.place_order(OrderRequest("1001", "NSE", "BUY", 10)))   # the order the operator finds in the broker app
    svc.resolve_unknown(user, o, "placed", real)
    run(svc.sync_order(o))
    assert o.broker_order_id == real and o.status == "FILLED"
    dup = submit(svc, ins, user, qty=13, key="dupcheck")
    with pytest.raises(ExecutionBlocked):                                    # cannot link two local orders to one broker order
        o2 = Order(idempotency_key="u2", broker_account_id=o.broker_account_id, instrument_id=ins.id, side="BUY",
                   order_type="MARKET", quantity=1, status="UNKNOWN")
        db.add(o2); db.commit()
        svc.resolve_unknown(user, o2, "placed", dup.broker_order_id)


def test_broker_reject_is_recorded_not_retried(env, db):
    svc, ins, user, *_ = env
    svc.broker.fail_next_place = "reject"
    o = submit(svc, ins, user, key="r1")
    assert o.status == "REJECTED" and run(svc.broker.get_orders()) == []


# ---- sync: open -> partial -> filled, cancel
class ScriptedBroker(MockBroker):
    """Open order whose status advances only when we say so."""
    def __init__(self):
        super().__init__()
        self.script = None

    async def place_order(self, req):
        oid = "S1"
        self._orders[oid] = OrderInfo(oid, "OPEN", req.side, req.quantity, 0, None, req.tag, req.broker_token)
        return oid

    async def get_order_status(self, oid):
        o = self._orders[oid]
        if self.script:
            o.status, o.filled_quantity, o.avg_price = self.script
        return o


def test_partial_then_full_fill_and_cancel_rest(db, user):
    ins = Instrument(exchange="NSE", symbol="DEMOA", broker_token="1001"); db.add(ins)
    db.add(RiskSettings(user_id=user.id, max_capital=D(1000000), max_order_value=D(100000), max_daily_loss=D(50000),
                        max_open_positions=5, max_quantity=1000, max_exposure=D(1000000), compliance={})); db.commit()
    b = ScriptedBroker(); run(b.authenticate())
    store = PriceStore(); store.set("1001", D("100"))
    svc = ExecutionService(db, b, settings=Settings(_env_file=None), price_store=store, clock=lambda: NOW)
    o = run(svc.submit(user, ins, "BUY", 10, key="p", source="manual"))
    assert o.status == "OPEN"                                                      # accepted != filled
    b.script = ("PARTIAL", 4, D("100"))
    run(svc.sync_order(o))
    assert o.status == "PARTIAL" and o.filled_quantity == 4 and db.scalar(select(Position)).quantity == 4
    b.script = ("PARTIAL", 4, D("100"))
    run(svc.sync_order(o))                                                          # no change -> no double fill
    assert db.scalar(select(Position)).quantity == 4
    b.script = ("FILLED", 10, D("101"))                                            # avg moved: delta price derived
    run(svc.sync_order(o))
    pos = db.scalar(select(Position))
    assert o.status == "FILLED" and pos.quantity == 10
    assert pos.avg_price == (D("100") * 4 + (D("101") * 10 - D("100") * 4)) / 10
    assert sum(t.quantity for t in db.scalars(select(Trade))) == 10
    for t in ("order_events", "execution_logs", "trades", "positions", "orders"):
        db.execute(text(f"DELETE FROM {t}"))
    for t in ("risk_settings", "broker_accounts", "instruments", "system_events"):
        db.execute(text(f"DELETE FROM {t}"))
    db.commit()


def test_cancel_open_order(env, db):
    svc, ins, user, *_ = env
    svc.broker.place_order_orig = svc.broker.place_order
    o = submit(svc, ins, user, "BUY", 5, order_type="LIMIT", price=D("50"), key="c1")   # limit below market -> open
    assert o.status == "SUBMITTED" or o.status == "OPEN"
    run(svc.cancel(o))
    assert o.status == "CANCELLED"
    with pytest.raises(ExecutionBlocked):
        run(svc.cancel(o))


# ---- position reconciliation: broker is the truth
def test_position_reconcile_corrects_drift_and_logs(env, db):
    svc, ins, user, *_ = env
    submit(svc, ins, user, key="b")
    pos = db.scalar(select(Position)); pos.quantity = 3; db.commit()               # local drift
    r = run(svc.reconcile_positions(user))
    assert r["discrepancies"] and db.scalar(select(Position)).quantity == 10
    assert db.scalar(select(SystemEvent).where(SystemEvent.component == "reconcile"))
    assert run(svc.reconcile_positions(user))["discrepancies"] == []              # now consistent
    svc.broker._positions.clear()                                                   # position closed elsewhere
    r = run(svc.reconcile_positions(user))
    assert db.scalar(select(Position)).quantity == 0 and r["discrepancies"]


def test_preview_has_no_side_effects(env, db):
    svc, ins, user, *_ = env
    acc = run(svc.ensure_account(user))
    p = svc.preview(user, acc, ins, "BUY", 10, None, "pv", "manual")
    assert p["can_submit"] and p["target"] == "mock"
    assert db.scalar(select(Order)) is None
    p = svc.preview(user, acc, ins, "BUY", 5000, None, "pv", "manual")
    assert not p["can_submit"] and p["risk"]["violations"][0]["code"] == "QTY_LIMIT"


# ---- compliance helpers
def test_compliance_validation_and_merge():
    assert compliance.validate_update({"static_ip_registered": True})
    for bad in ({"x": 1}, {"static_ip_registered": "yes"}, {"algo_registration_status": "maybe"},
                {"broker_written_confirmation": True}):
        with pytest.raises(ValueError):
            compliance.validate_update(bad)
    m = compliance.merge({}, {"operator_acknowledged": True})
    assert "acknowledged_at" in m
    assert "acknowledged_at" not in compliance.merge(m, {"operator_acknowledged": False})
    s = Settings(_env_file=None, live_trading_enabled=True)
    assert compliance.check({}, s, "sandbox", "auto").allowed and compliance.check({}, s, "mock", "auto").allowed
    g = compliance.check({}, s, "production", "auto")
    assert not g.allowed and len(g.missing) == 4
