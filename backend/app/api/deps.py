import uuid

from fastapi import Cookie, Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.database.session import get_db
from app.models import User

SAFE = {"GET", "HEAD", "OPTIONS"}


def current_user(request: Request, access_token: str | None = Cookie(default=None),
                 x_csrf_token: str | None = Header(default=None),
                 db: Session = Depends(get_db)) -> User:
    claims = decode_access_token(access_token) if access_token else None
    if not claims:
        raise HTTPException(401, "Not authenticated")
    if request.method not in SAFE and x_csrf_token != claims["csrf"]:
        raise HTTPException(403, "CSRF token missing or invalid")
    user = db.get(User, uuid.UUID(claims["sub"]))
    if not user or not user.is_active:
        raise HTTPException(401, "Not authenticated")
    return user
