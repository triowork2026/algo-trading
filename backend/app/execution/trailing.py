"""Stepped trailing stop (pure functions, shared by backtests, paper trading and the broker simulator).

Rule: the stop starts at the strategy's stop-loss. Every time the price makes a new high at least one *jump* above the
reference level (initially the entry price) the stop and the reference both move up by that jump. The stop never moves down.
The jump is trailing_stop_pct of the entry price, rounded to the tick (at least one tick). This mirrors Dhan's Super Order
``trailingJump`` ("price jump by which the stop-loss should be trailed"); how Dhan applies it exactly is UNVERIFIED."""
from decimal import ROUND_FLOOR, Decimal as D

TICK = D("0.05")


def jump_for(entry: D, trail_pct, tick: D | None = None) -> D:
    """Rupee jump for a trailing_stop_pct: percent of entry, rounded to the tick, never below one tick."""
    tick = tick if tick and tick > 0 else TICK
    j = (entry * D(str(trail_pct)) / 100 / tick).quantize(D(1), rounding=ROUND_FLOOR) * tick
    return max(j, tick)


def advance(stop: D, ref: D, high: D, jump: D) -> tuple[D, D]:
    """Move (stop, ref) up by whole jumps for a new high. Returns the unchanged pair if the high is not a full jump above ref."""
    if jump <= 0 or high < ref + jump:
        return stop, ref
    n = int((high - ref) / jump)   # whole jumps (Decimal division, truncated)
    return stop + n * jump, ref + n * jump
