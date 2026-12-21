"""Seed the single client user: python -m app.cli create-user EMAIL (prompts for password)."""
import getpass
import sys

from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.database.session import get_engine
from app.models import User


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] != "create-user":
        sys.exit("usage: python -m app.cli create-user EMAIL")
    pw = getpass.getpass("Password (min 12 chars): ")
    if len(pw) < 12:
        sys.exit("password too short")
    with Session(get_engine()) as db:
        if db.query(User).count():
            sys.exit("a user already exists; single-client system")
        db.add(User(email=sys.argv[2].lower(), password_hash=hash_password(pw)))
        db.commit()
    print("created")


if __name__ == "__main__":
    main()
