"""Compliance gate. Real-money (production) orders are blocked unless the client has recorded the required
confirmations. Mock and sandbox targets move no real money and are not gated (but are labelled).
Nothing here claims regulatory approval: it only records what the client attests and enforces that it is recorded."""
from dataclasses import dataclass
from datetime import datetime, timezone

from app.core.config import Settings

ALGO_STATUSES = ("unknown", "not_required", "registered", "pending")
RESOLVED_ALGO = ("not_required", "registered")
FIELDS = {"broker_written_confirmation": bool, "confirmation_reference": str, "static_ip_registered": bool,
          "static_ip": str, "algo_registration_status": str, "operator_acknowledged": bool, "notes": str}


@dataclass
class GateResult:
    allowed: bool
    target: str  # mock | sandbox | production
    missing: list[str]


def target_of(broker) -> str:
    if getattr(broker, "is_mock", False):
        return "mock"
    return "sandbox" if getattr(broker, "is_sandbox", False) else "production"


def target_of_settings(settings: Settings) -> str:
    if settings.broker == "mock":
        return "mock"
    return "sandbox" if settings.dhan_env == "sandbox" else "production"


def check(compliance: dict | None, settings: Settings, target: str, mode: str) -> GateResult:
    """mode: 'manual' | 'auto'."""
    if target in ("mock", "sandbox"):
        return GateResult(True, target, [])
    c = compliance or {}
    missing: list[str] = []
    if not settings.live_trading_enabled:
        missing.append("LIVE_TRADING_ENABLED is false (server setting)")
    if not c.get("static_ip_registered"):
        missing.append("static IP registered with the broker")
    if not c.get("operator_acknowledged"):
        missing.append("operator acknowledgement of regulatory responsibility")
    if mode == "auto":
        if not (c.get("broker_written_confirmation") and str(c.get("confirmation_reference", "")).strip()):
            missing.append("written broker confirmation (with reference) that automated trading is permitted")
        if c.get("algo_registration_status", "unknown") not in RESOLVED_ALGO:
            missing.append("algo registration status resolved (not_required or registered)")
    return GateResult(not missing, target, missing)


def validate_update(data: dict) -> dict:
    out = {}
    for k, v in data.items():
        if k not in FIELDS:
            raise ValueError(f"unknown field {k}")
        if not isinstance(v, FIELDS[k]):
            raise ValueError(f"{k} must be {FIELDS[k].__name__}")
        if isinstance(v, str) and len(v) > 300:
            raise ValueError(f"{k} too long")
        out[k] = v
    if "algo_registration_status" in out and out["algo_registration_status"] not in ALGO_STATUSES:
        raise ValueError("algo_registration_status must be one of " + ", ".join(ALGO_STATUSES))
    if out.get("broker_written_confirmation") and not str(out.get("confirmation_reference", "")).strip():
        raise ValueError("a confirmation reference is required with broker_written_confirmation")
    return out


def merge(current: dict | None, update: dict) -> dict:
    new = {**(current or {}), **update}
    if update.get("operator_acknowledged") and not (current or {}).get("operator_acknowledged"):
        new["acknowledged_at"] = datetime.now(timezone.utc).isoformat()
    if update.get("operator_acknowledged") is False:
        new.pop("acknowledged_at", None)
    if new.get("broker_written_confirmation") and not str(new.get("confirmation_reference", "")).strip():
        raise ValueError("a confirmation reference is required with broker_written_confirmation")
    return new
