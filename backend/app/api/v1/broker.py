from fastapi import APIRouter, Depends

from app.api.deps import current_user
from app.core.config import get_settings
from app.models import User

router = APIRouter(prefix="/broker", tags=["broker"])


@router.get("/status")
def status(user: User = Depends(current_user)):
    s = get_settings()
    return {"broker": s.broker, "is_mock": s.is_simulated, "live_trading_enabled": s.live_trading_enabled,
            "note": (f"{s.broker} runs on the built-in simulator: synthetic demo data, no connection to that broker."
                     if s.is_simulated else "")}
