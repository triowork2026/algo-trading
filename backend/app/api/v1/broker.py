from fastapi import APIRouter, Depends

from app.api.deps import current_user
from app.core.config import get_settings
from app.models import User

router = APIRouter(prefix="/broker", tags=["broker"])


@router.get("/status")
def status(user: User = Depends(current_user)):
    s = get_settings()
    return {"broker": s.broker, "is_mock": s.broker == "mock", "live_trading_enabled": s.live_trading_enabled,
            "note": "Mock broker returns synthetic demo data only." if s.broker == "mock" else ""}
