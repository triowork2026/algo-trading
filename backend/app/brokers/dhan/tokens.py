"""Dhan access-token lifecycle: where the live token comes from, when it expires, and renewal.

Dhan access tokens last 24 hours. Renewal uses the documented ``GET https://api.dhan.co/v2/RenewToken`` (headers
``access-token`` + ``dhanClientId``): it only works while the current token is still valid and returns a new token for another
24 h. An expired token cannot be renewed: the operator generates a new one at web.dhan.co and runs
``python -m app.tools.set_token`` (auto-generating via PIN+TOTP is deliberately NOT implemented: it would mean storing the
account PIN and TOTP seed). Not verified against a live account.

Storage: the token in ``.env`` is the starting point. A renewed token is written to ``TOKEN_STORE_DIR`` (0600 files, encrypted with
ENCRYPTION_KEY when set; required in production) so the API and every worker see it. If the operator later changes the token in
``.env``, that wins (the stored entry remembers which env token it was derived from). Tokens are never logged or returned by the API.
"""
import base64
import hashlib
import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from app.brokers.base import BrokerAuthError, BrokerError

log = logging.getLogger(__name__)
RENEW_URL = "https://api.dhan.co/v2/RenewToken"
PROFILE_URL = "https://api.dhan.co/v2/profile"
ROLES = ("order", "feed")
IST = timezone(timedelta(hours=5, minutes=30))
_TOKEN = re.compile(r"^[A-Za-z0-9._\-]{20,4096}$")
FALLBACK_VALIDITY = timedelta(hours=23)   # docs: "usually 24 hours"; used only when the response carries no usable expiry


def _hash(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()[:32]


def jwt_expiry(token: str) -> datetime | None:
    """Best-effort read of the ``exp`` claim (no signature check: used only to know when to renew)."""
    try:
        p = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
        return datetime.fromtimestamp(int(claims["exp"]), timezone.utc)
    except Exception:  # noqa: BLE001 - not a JWT / no exp: unknown
        return None


def _parse_expiry(v) -> datetime | None:
    if not isinstance(v, str) or not v:
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=IST)).astimezone(timezone.utc)   # Dhan is IST: naive stamps are IST


@dataclass(frozen=True)
class Creds:
    client_id: str
    token: str
    expires_at: datetime | None
    source: str                  # "env" | "renewed"
    renewed_at: datetime | None = None

    def __repr__(self) -> str:
        return f"Creds(client_id={self.client_id}, token=***, expires_at={self.expires_at}, source={self.source})"


class TokenStore:
    def __init__(self, directory: str | Path, encryption_key: str = ""):
        self.dir = Path(directory)
        self._fernet = None
        if encryption_key:
            from cryptography.fernet import Fernet
            self._fernet = Fernet(encryption_key.encode())

    def _path(self, role: str) -> Path:
        assert role in ROLES
        return self.dir / f"dhan_{role}.token"

    def load(self, role: str) -> dict | None:
        try:
            raw = self._path(role).read_bytes()
            if self._fernet:
                raw = self._fernet.decrypt(raw)
            d = json.loads(raw)
            return d if isinstance(d, dict) and isinstance(d.get("token"), str) else None
        except Exception:  # noqa: BLE001 - missing/corrupt/foreign-key file: treated as "no stored token"
            return None

    def save(self, role: str, entry: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(entry).encode()
        if self._fernet:
            raw = self._fernet.encrypt(raw)
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".tok-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._path(role))   # atomic: readers never see a half-written file
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def store_for(s) -> TokenStore:
    return TokenStore(s.token_store_dir, s.encryption_key)


def env_credentials(role: str, s) -> tuple[str, str]:
    return ((s.dhan_client_id, s.dhan_access_token) if role == "order" else (s.dhan_feed_client_id, s.dhan_feed_access_token))


def resolve(role: str, s, store: TokenStore | None = None) -> Creds:
    """The credentials to use right now (renewed token if newer than .env, else the .env token)."""
    cid, tok = env_credentials(role, s)
    if not (cid and tok):
        return Creds(cid, tok, None, "env")
    e = (store or store_for(s)).load(role)
    if e and e.get("client_id") == cid and e.get("base") == _hash(tok):
        exp = _parse_expiry(e.get("expires_at"))
        return Creds(cid, e["token"], exp, "renewed", _parse_expiry(e.get("renewed_at")))
    return Creds(cid, tok, jwt_expiry(tok), "env")


def status(role: str, s, now: datetime | None = None, store: TokenStore | None = None, renew_before_h: float | None = None) -> dict:
    """Safe-to-show view (no token)."""
    now = now or datetime.now(timezone.utc)
    c = resolve(role, s, store)
    if not (c.client_id and c.token):
        return {"state": "missing", "expires_at": None, "remaining_s": None, "source": None, "renewed_at": None}
    rb = (renew_before_h if renew_before_h is not None else s.token_renew_before_hours) * 3600
    if c.expires_at is None:
        state, rem = "unknown", None
    else:
        rem = int((c.expires_at - now).total_seconds())
        state = "expired" if rem <= 0 else "expiring" if rem < rb else "valid"
    return {"state": state, "expires_at": c.expires_at.isoformat() if c.expires_at else None, "remaining_s": rem,
            "source": c.source, "renewed_at": c.renewed_at.isoformat() if c.renewed_at else None}


async def renew(role: str, s, *, store: TokenStore | None = None, transport: httpx.AsyncBaseTransport | None = None,
                now: datetime | None = None) -> Creds:
    """Renew the active token for another 24 h and persist it. Raises BrokerAuthError if the token is expired/invalid
    (the operator must generate a new one), BrokerError for anything else. Never puts a token or response body in an error."""
    store = store or store_for(s)
    now = now or datetime.now(timezone.utc)
    cur = resolve(role, s, store)
    if not (cur.client_id and cur.token):
        raise BrokerAuthError(f"no {role} token configured")
    if cur.expires_at is not None and cur.expires_at <= now:
        raise BrokerAuthError(f"{role} token has expired and cannot be renewed: generate a new one at web.dhan.co and run set_token")
    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport) as http:
            r = await http.get(RENEW_URL, headers={"access-token": cur.token, "dhanClientId": cur.client_id, "Accept": "application/json"})
    except httpx.HTTPError as e:
        raise BrokerError(f"token renewal request failed: {type(e).__name__}") from None
    if r.status_code in (401, 403):
        raise BrokerAuthError(f"{role} token was rejected (expired or invalid): generate a new one at web.dhan.co and run set_token")
    if r.status_code == 429:
        raise BrokerError("token renewal rate limited; will retry")
    if r.status_code != 200:
        raise BrokerError(f"token renewal failed: HTTP {r.status_code}")
    try:
        j = r.json()
        new = j["accessToken"]
        ok = isinstance(new, str) and _TOKEN.match(new) and str(j.get("dhanClientId", cur.client_id)) == str(cur.client_id)
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        raise BrokerError("token renewal returned an unexpected response (nothing was changed)")
    exp = _parse_expiry(j.get("expiryTime")) or jwt_expiry(new) or (now + FALLBACK_VALIDITY)
    _, env_tok = env_credentials(role, s)
    store.save(role, {"client_id": cur.client_id, "token": new, "expires_at": exp.isoformat(), "renewed_at": now.isoformat(),
                      "base": _hash(env_tok)})
    log.info("dhan %s token renewed; expires %s", role, exp.isoformat())
    return Creds(cur.client_id, new, exp, "renewed", now)


async def validate(client_id: str, token: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Documented read-only check (GET /v2/profile) that a token works. Raises BrokerAuthError/BrokerError."""
    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport) as http:
            r = await http.get(PROFILE_URL, headers={"access-token": token, "dhanClientId": client_id, "Accept": "application/json"})
    except httpx.HTTPError as e:
        raise BrokerError(f"token check failed: {type(e).__name__}") from None
    if r.status_code in (401, 403):
        raise BrokerAuthError("Dhan rejected this token (invalid or expired)")
    if r.status_code != 200:
        raise BrokerError(f"token check failed: HTTP {r.status_code}")


def set_token(role: str, s, token: str, *, store: TokenStore | None = None, now: datetime | None = None) -> Creds:
    """Store an operator-supplied token (already validated). Shared with every process; .env is not edited."""
    if not _TOKEN.match(token):
        raise ValueError("that does not look like a Dhan access token")
    cid, env_tok = env_credentials(role, s)
    if not cid:
        raise ValueError(f"no client id configured for the {role} token (set DHAN_{'FEED_' if role == 'feed' else ''}CLIENT_ID)")
    now = now or datetime.now(timezone.utc)
    exp = jwt_expiry(token) or (now + FALLBACK_VALIDITY)
    (store or store_for(s)).save(role, {"client_id": cid, "token": token, "expires_at": exp.isoformat(), "renewed_at": now.isoformat(),
                                        "base": _hash(env_tok)})
    return Creds(cid, token, exp, "renewed", now)
