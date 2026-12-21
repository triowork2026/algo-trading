import { PROTECTION_LABEL } from "../types/trading";

/** Shows whether broker-side stop-loss/target orders are in place. "UNPROTECTED" needs immediate attention. */
export function ProtectionBadge({ state, stop, target, trail, current }: { state?: string; stop?: string | null; target?: string | null; trail?: string | null; current?: string | null }) {
  if (!state || state === "none") return <span className="text-secondary small">none</span>;
  const cls = state === "unprotected" ? "danger" : state === "active" ? "success" : state === "pending" ? "info" : "secondary";
  const sl = current ?? stop;   // the stop as the broker holds it now (it rises when trailing)
  const lv = sl && target ? ` SL ${Number(sl)}${trail ? " (trailing)" : ""} / TP ${Number(target)}` : "";
  return <span className={`badge text-bg-${cls}`} title={lv.trim()}>{PROTECTION_LABEL[state] ?? state}{state === "active" || state === "pending" ? lv : ""}</span>;
}
