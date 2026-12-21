import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.config import get_settings
from app.core.security import create_access_token, new_csrf_token, verify_password
from app.database.session import get_db
from app.models import AuditLog, User

router = APIRouter(prefix="/auth", tags=["auth"])
_attempts: dict[str, deque] = defaultdict(deque)
_DUMMY_HASH = None


class LoginIn(BaseModel):
    email: str
    password: str


def _rate_limit(key: str) -> None:
    s = get_settings()
    q = _attempts[key]
    now = time.monotonic()
    while q and now - q[0] > s.login_window_seconds:
        q.popleft()
    if len(q) >= s.login_max_attempts:
        raise HTTPException(429, "Too many login attempts")


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "?"
    _rate_limit(f"{ip}|{body.email.lower()}")
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    ok = bool(user and user.is_active and verify_password(body.password, user.password_hash))
    db.add(AuditLog(user_id=user.id if user else None, action="login_success" if ok else "login_failed",
                    detail={"email": body.email.lower()}, ip=ip))
    db.commit()
    if not ok:
        _attempts[f"{ip}|{body.email.lower()}"].append(time.monotonic())
        raise HTTPException(401, "Invalid credentials")
    csrf = new_csrf_token()
    s = get_settings()
    response.set_cookie("access_token", create_access_token(str(user.id), csrf), httponly=True,
                        secure=s.cookie_secure, samesite="strict", max_age=s.access_token_minutes * 60)
    return {"email": user.email, "csrf_token": csrf}


@router.post("/logout")
def logout(response: Response, user: User = Depends(current_user)):
    response.delete_cookie("access_token")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return {"email": user.email}
