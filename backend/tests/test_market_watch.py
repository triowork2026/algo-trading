from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.execution.prices import prices
from app.market_data.sessions import IST
from app.models import Instrument, LatestPrice, MarketCandle, RiskSettings, User
from app.workers.market_loop import wanted_instruments


@pytest.fixture
def ac(client, user, db):
    r = client.post("/api/v1/auth/login", json={"email": "me@example.com", "password": "correct-horse-battery"})
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    db.add_all([Instrument(exchange="NSE", symbol="DEMOA", broker_token="1001", name="Demo Alpha"),
                Instrument(exchange="BSE", symbol="DEMOC", broker_token="2001")])
    db.add(RiskSettings(user_id=user.id, stale_price_seconds=30, compliance={})); db.commit()
    yield client
    prices._p.clear()


def test_requires_auth(client):
    assert client.get("/api/v1/market/watchlist").status_code == 401
    assert client.post("/api/v1/market/watchlist", json={"exchange": "NSE", "symbol": "X"}).status_code == 401


def test_add_list_remove_and_validation(ac):
    assert ac.get("/api/v1/market/watchlist").json()["items"] == []
    assert ac.post("/api/v1/market/watchlist", json={"exchange": "NSE", "symbol": "demoa"}).status_code == 201     # case-insensitive
    assert ac.post("/api/v1/market/watchlist", json={"exchange": "NSE", "symbol": "DEMOA"}).status_code == 409
    assert ac.post("/api/v1/market/watchlist", json={"exchange": "NSE", "symbol": "NOPE"}).status_code == 404
    assert ac.post("/api/v1/market/watchlist", json={"exchange": "NYSE", "symbol": "DEMOA"}).status_code == 422
    assert ac.post("/api/v1/market/watchlist", json={"exchange": "NSE", "symbol": "a;drop"}).status_code == 422
    ac.post("/api/v1/market/watchlist", json={"exchange": "BSE", "symbol": "DEMOC"})
    assert [(i["exchange"], i["symbol"]) for i in ac.get("/api/v1/market/watchlist").json()["items"]] == [("BSE", "DEMOC"), ("NSE", "DEMOA")]
    assert ac.delete("/api/v1/market/watchlist/NSE/DEMOA").status_code == 200
    assert ac.delete("/api/v1/market/watchlist/NSE/DEMOA").status_code == 404
    assert ac.delete("/api/v1/market/watchlist/NSE/bad;sym").status_code in (404, 422)


def test_price_freshness_and_todays_range_from_candles(ac, db):
    ac.post("/api/v1/market/watchlist", json={"exchange": "NSE", "symbol": "DEMOA"})
    row = ac.get("/api/v1/market/watchlist").json()["items"][0]
    assert row["price"] is None and row["stale"] is True and row["change"] is None          # no data: never invented
    ins = db.scalar(select(Instrument).where(Instrument.symbol == "DEMOA"))
    today = datetime.now(IST).replace(hour=10, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    for i, (o, h, l, c) in enumerate([(100, 103, 99, 102), (102, 105, 101, 104)]):
        db.add(MarketCandle(instrument_id=ins.id, timeframe="1m", ts=today + timedelta(minutes=i), open=D(o), high=D(h), low=D(l), close=D(c), volume=1))
    # yesterday's candle must not leak into today's range
    db.add(MarketCandle(instrument_id=ins.id, timeframe="1m", ts=today - timedelta(days=1), open=D(1), high=D(500), low=D(1), close=D(1), volume=1))
    now = datetime.now(timezone.utc)
    db.add(LatestPrice(broker_token="1001", price=D("104.5"), price_ts=now - timedelta(seconds=3), received_at=now)); db.commit()
    row = ac.get("/api/v1/market/watchlist").json()["items"][0]
    assert row["price"] == "104.5000" and row["stale"] is False and 2 < row["age_s"] < 10
    assert (row["day_open"], row["day_high"], row["day_low"]) == ("100.0000", "105.0000", "99.0000")
    assert row["change"] == "4.5000" and row["change_pct"] == 4.5
    db.merge(LatestPrice(broker_token="1001", price=D("104.5"), price_ts=now - timedelta(minutes=5), received_at=now)); db.commit()
    assert ac.get("/api/v1/market/watchlist").json()["items"][0]["stale"] is True            # old price is flagged, not hidden


def test_watchlists_are_per_user_and_limit_enforced(ac, db):
    other = User(email="o@example.com", password_hash="x"); db.add(other); db.commit()
    from app.models import WatchlistItem
    ins = db.scalar(select(Instrument).where(Instrument.symbol == "DEMOC"))
    db.add(WatchlistItem(user_id=other.id, instrument_id=ins.id)); db.commit()
    assert ac.get("/api/v1/market/watchlist").json()["items"] == []
    for n in range(50):
        db.add(Instrument(exchange="NSE", symbol=f"S{n}", broker_token=f"t{n}"))
    db.commit()
    for n in range(50):
        assert ac.post("/api/v1/market/watchlist", json={"exchange": "NSE", "symbol": f"S{n}"}).status_code == 201
    assert ac.post("/api/v1/market/watchlist", json={"exchange": "NSE", "symbol": "DEMOA"}).status_code == 409


def test_market_worker_streams_watchlist_symbols(ac, db):
    from app.core.config import Settings
    ac.post("/api/v1/market/watchlist", json={"exchange": "BSE", "symbol": "DEMOC"})
    assert [i.symbol for i in wanted_instruments(db, Settings(_env_file=None))] == ["DEMOC"]
