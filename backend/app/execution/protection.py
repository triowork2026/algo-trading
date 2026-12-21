"""Protective (stop-loss + target) order helpers. Pure functions; no I/O."""
from decimal import ROUND_HALF_UP, Decimal as D

from app.core.config import Settings

LIVE = ("pending", "active", "unprotected")   # protection states that still need syncing / attention
MIN_GAP_PCT = D("0.1")                        # stop and target must sit at least 0.1% away from the entry


def brackets_supported(settings: Settings) -> bool:
    """Whether the configured broker can hold broker-resident stop/target legs (decided without network access)."""
    if settings.is_simulated:
        return True
    return settings.broker == "dhan" and settings.dhan_env == "production"   # Dhan sandbox has no Super Order endpoints


def quantize(price: D, tick: D) -> D:
    tick = tick if tick and tick > 0 else D("0.05")
    return (price / tick).quantize(D(1), rounding=ROUND_HALF_UP) * tick


def protection_prices(ref: D, stop_pct, target_pct, tick: D) -> tuple[D, D]:
    stop = quantize(ref * (1 - D(str(stop_pct)) / 100), tick)
    target = quantize(ref * (1 + D(str(target_pct)) / 100), tick)
    return stop, target


def validate_protection(side: str, entry: D, stop: D | None, target: D | None) -> list[str]:
    """Problems (empty = ok). Long-only: stop below entry, target above, both required."""
    if stop is None and target is None:
        return []
    if stop is None or target is None:
        return ["both a stop-loss and a target are required"]
    out = []
    if side != "BUY":
        out.append("protective orders apply to BUY entries only (long-only)")
    if stop <= 0:
        out.append("stop must be positive")
    if entry > 0 and stop > entry * (1 - MIN_GAP_PCT / 100):
        out.append("stop must be below the entry price")
    if entry > 0 and target < entry * (1 + MIN_GAP_PCT / 100):
        out.append("target must be above the entry price")
    return out


def validate_trailing(entry: D, stop: D | None, target: D | None, jump: D | None) -> list[str]:
    """A trailing stop rides on a bracket: it needs stop and target, a positive jump, and room between entry and target."""
    if jump is None:
        return []
    if stop is None or target is None:
        return ["a trailing stop needs a stop-loss and a target"]
    if jump <= 0:
        return ["trailing jump must be positive"]
    if entry > 0 and target > entry and jump >= target - entry:
        return ["trailing jump must be smaller than the distance from entry to target"]
    return []


def marketable_limit(ref: D, tick: D, buffer_pct: float) -> D:
    """Entry LIMIT price that behaves like a market order with bounded slippage (brackets need a limit entry)."""
    return quantize(ref * (1 + D(str(buffer_pct)) / 100), tick)
