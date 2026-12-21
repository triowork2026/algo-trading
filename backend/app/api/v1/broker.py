import asyncio
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.brokers.base import BrokerAuthError, BrokerError
from app.brokers.dhan import tokens
from app.brokers.registry import get_broker
from app.core.config import get_settings
from app.database.session import get_db
from app.execution import compliance, protection
from app.models import AuditLog, Instrument, User
from app.services import heartbeat

router = APIRouter(prefix="/broker", tags=["broker"])


@router.get("/status")
def status(user: User = Depends(current_user)):
    s = get_settings()
    return {"broker": s.broker, "is_mock": s.is_simulated, "live_trading_enabled": s.live_trading_enabled,
            "note": (f"{s.broker} runs on the built-in simulator: synthetic demo data, no connection to that broker."
                     if s.is_simulated else "")}


@router.get("/connection")
def connection(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Configuration view only (no network call, no secrets): which broker, which environment, what is configured."""
    st = get_settings()
    beats = heartbeat.last_beats(db)
    mb = beats.get("market_loop")
    return {"broker": st.broker, "simulated": st.is_simulated, "target": compliance.target_of_settings(st),
            "environment": st.dhan_env if st.broker == "dhan" else None, "live_trading_enabled": st.live_trading_enabled,
            "credentials": {"order_client_id": bool(st.dhan_client_id), "order_token": bool(st.dhan_access_token),
                            "feed_client_id": bool(st.dhan_feed_client_id), "feed_token": bool(st.dhan_feed_access_token)},
            "tokens": ({"order": tokens.status("order", st), "feed": tokens.status("feed", st),
                        "renewal": (beats.get("token_renewal") or {}).get("message"),
                        "renewal_enabled": bool(st.broker == "dhan" and st.dhan_env == "production")} if st.broker == "dhan" else None),
            "capabilities": {"protective_orders": protection.brackets_supported(st), "live_feed": bool(st.dhan_feed_access_token) and not st.is_simulated},
            "market_feed": ({"message": mb["message"], "at": mb["at"]} if mb else None),
            "instruments": db.scalar(select(func.count()).select_from(Instrument)),
            "note": (f"{st.broker} runs on the built-in simulator: synthetic data, no connection to that broker." if st.is_simulated else
                     "Credentials live only in the server .env; they are never shown or editable here.")}


@router.post("/test")
def test_connection(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Read-only check: authenticate, verify the account identity and read funds. Never places or changes anything."""
    st = get_settings()
    out = {"ok": False, "broker": st.broker, "checked_at": datetime.now(timezone.utc).isoformat()}

    async def go():
        b = get_broker(st.broker)
        try:
            await b.authenticate()
            prof, funds = await b.get_profile(), await b.get_funds()
            return {"client_id": prof.client_id, "name": prof.name, "available": str(funds.available), "total": str(funds.total)}
        finally:
            close = getattr(b, "aclose", None)
            if close:
                await close()
    try:
        out.update(ok=True, account=asyncio.run(go()))
    except BrokerError as e:
        out["error"] = str(e)[:200]   # adapters never put tokens in messages
    except Exception as e:  # noqa: BLE001 - e.g. missing credentials raise at construction
        out["error"] = f"{type(e).__name__}: {str(e)[:150]}"
    db.add(AuditLog(user_id=user.id, action="broker_connection_tested", detail={"ok": out["ok"], "broker": st.broker}))
    db.commit()
    return out


@router.post("/token/renew")
def renew_token(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Renew the order token now (Dhan RenewToken; works only while the token is still valid). Returns expiry only, never the token."""
    st = get_settings()
    if st.broker != "dhan" or st.dhan_env != "production":
        raise HTTPException(409, "token renewal applies to a production Dhan account only")
    out = {"ok": False}
    try:
        asyncio.run(tokens.renew("order", st))
        out["ok"] = True
    except BrokerAuthError as e:
        out["error"], out["action_needed"] = str(e)[:200], True
    except BrokerError as e:
        out["error"] = str(e)[:200]
    out["token"] = tokens.status("order", st)
    db.add(AuditLog(user_id=user.id, action="broker_token_renewed" if out["ok"] else "broker_token_renew_failed", detail={"ok": out["ok"]}))
    db.commit()
    return out
