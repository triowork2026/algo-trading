"""Store a fresh Dhan access token after the old one expired.   python -m app.tools.set_token order|feed

The token is read from a hidden prompt (or stdin when piped), never from the command line (shell history/process list).
It is checked against Dhan's read-only profile endpoint, then stored encrypted in TOKEN_STORE_DIR where the API and all workers pick it up."""
import asyncio
import getpass
import sys

from app.brokers.base import BrokerError
from app.brokers.dhan import tokens
from app.core.config import get_settings


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in tokens.ROLES:
        print("usage: python -m app.tools.set_token order|feed")
        return 2
    role, s = argv[0], get_settings()
    cid, _ = tokens.env_credentials(role, s)
    if not cid:
        print(f"no client id configured for the {role} token in the environment")
        return 2
    token = (getpass.getpass("Paste the new Dhan access token (hidden): ") if sys.stdin.isatty() else sys.stdin.readline()).strip()
    try:
        asyncio.run(tokens.validate(cid, token))
        c = tokens.set_token(role, s, token)
    except (BrokerError, ValueError) as e:
        print(f"not stored: {e}")
        return 1
    print(f"stored; {role} token expires {c.expires_at.isoformat()} (UTC)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
