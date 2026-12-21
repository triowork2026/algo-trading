"""NSE/BSE cash-equity session rules in Asia/Kolkata. Holidays are injected, never hardcoded:
load the exchange holiday calendar from the official circular into a JSON list of ISO dates."""
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
OPEN = time(9, 15)
CLOSE = time(15, 30)


class MarketCalendar:
    def __init__(self, holidays: set[date] | None = None):
        self.holidays = holidays or set()

    @classmethod
    def from_json(cls, path: str | Path) -> "MarketCalendar":
        return cls({date.fromisoformat(d) for d in json.loads(Path(path).read_text())})

    def is_trading_day(self, d: date) -> bool:
        return d.weekday() < 5 and d not in self.holidays

    def session_bounds(self, d: date) -> tuple[datetime, datetime]:
        return datetime.combine(d, OPEN, IST), datetime.combine(d, CLOSE, IST)

    def is_open(self, ts: datetime) -> bool:
        ts = ts.astimezone(IST)
        if not self.is_trading_day(ts.date()):
            return False
        start, end = self.session_bounds(ts.date())
        return start <= ts < end

    def next_open(self, ts: datetime) -> datetime:
        ts = ts.astimezone(IST)
        d = ts.date()
        if self.is_trading_day(d) and ts < self.session_bounds(d)[0]:
            return self.session_bounds(d)[0]
        d += timedelta(days=1)
        while not self.is_trading_day(d):
            d += timedelta(days=1)
        return self.session_bounds(d)[0]
