"""Container healthcheck: exit 0 only if the named worker's heartbeat is fresh. Usage: python -m app.workers.healthcheck NAME"""
import sys
from datetime import datetime, timezone

from app.database.session import get_db
from app.services import heartbeat

MAX_AGE_S = 120


def main(name: str) -> int:
    db = next(get_db())
    try:
        b = heartbeat.last_beats(db).get(name)
    finally:
        db.close()
    if not b:
        return 1
    return 0 if (datetime.now(timezone.utc) - datetime.fromisoformat(b["at"])).total_seconds() <= MAX_AGE_S else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]) if len(sys.argv) == 2 else 2)
