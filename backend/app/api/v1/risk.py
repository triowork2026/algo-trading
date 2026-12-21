from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.database.session import get_db
from app.models import User
from app.services import risk_service as svc

router = APIRouter(prefix="/risk", tags=["risk"])


class KillIn(BaseModel):
    enabled: bool
    confirm: bool = False


@router.get("/settings")
def get_settings(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return svc.serialize(svc.get_settings(db, user))


@router.put("/settings")
def put_settings(body: dict[str, Any], user: User = Depends(current_user), db: Session = Depends(get_db)):
    body = {k: v for k, v in body.items() if k not in ("kill_switch", "unconfigured")}  # kill switch has its own endpoint
    try:
        return svc.serialize(svc.update_settings(db, user, body))
    except (svc.RiskError, ArithmeticError, ValueError) as e:
        raise HTTPException(422, str(e)) from None


@router.post("/kill-switch")
def kill_switch(body: KillIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not body.enabled and not body.confirm:
        raise HTTPException(422, "confirm=true is required to disable the kill switch")
    return svc.set_kill_switch(db, user, body.enabled)
