import os

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://algo:devpass@127.0.0.1:55432/algotrade_test")
os.environ["LOGIN_MAX_ATTEMPTS"] = "5"
os.environ["BROKER"] = "mock"  # tests must never pick up a real broker from a local .env
os.environ["DHAN_ENV"] = "sandbox"
os.environ["DHAN_CLIENT_ID"] = ""      # never let tests see real credentials from a local .env
os.environ["DHAN_ACCESS_TOKEN"] = ""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password
from app.database import session as dbs


@pytest.fixture(scope="session", autouse=True)
def _db():
    admin = create_engine(get_settings().database_url.rsplit("/", 1)[0] + "/algotrade",
                          isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text("DROP DATABASE IF EXISTS algotrade_test"))
        c.execute(text("CREATE DATABASE algotrade_test"))
    from alembic import command
    from alembic.config import Config
    command.upgrade(Config("alembic.ini"), "head")  # tests run real migrations
    yield


@pytest.fixture
def db():
    with Session(dbs.get_engine()) as s:
        yield s
        s.rollback()
        for t in ("audit_logs", "users"):
            s.execute(text(f"DELETE FROM {t}"))
        s.commit()


@pytest.fixture
def client(db):
    from app.api.v1 import auth
    auth._attempts.clear()
    from app.main import app
    return TestClient(app)


@pytest.fixture
def user(db):
    from app.models import User
    u = User(email="me@example.com", password_hash=hash_password("correct-horse-battery"))
    db.add(u)
    db.commit()
    return u
