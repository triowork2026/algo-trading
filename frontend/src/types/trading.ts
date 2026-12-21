export interface Order {
  id: string; symbol: string | null; side: "BUY" | "SELL"; type: string; quantity: number; filled_quantity: number;
  price: string | null; avg_fill_price: string | null; status: string; broker_order_id: string | null; created_at: string | null; needs_attention: boolean;
  stop_price?: string | null; target_price?: string | null; trail_jump?: string | null; current_stop?: string | null; protection?: string; legs?: Record<string, { status: string; filled: number }>;
  events?: { type: string; payload: Record<string, unknown>; at: string }[];
}
export interface Preview {
  target: string; gate: { allowed: boolean; missing: string[] }; risk: { approved: boolean; violations: { code: string; msg: string }[] };
  protection_problems?: string[]; stop_price?: string | null; target_price?: string | null; trail_jump?: string | null;
  reference_price: string; price_known: boolean; price_age_s: number | null; can_submit: boolean; quantity?: number; expired?: boolean;
}
export interface Signal {
  id: string; strategy: string; strategy_mode: string; version: number; symbol: string; side: string; status: string;
  reasons: string[] | Record<string, unknown>; blocked: { stage: string; reason?: string } | null; candle_refs: Record<string, string>;
  created_at: string | null; age_s: number | null; expired: boolean;
}
export interface Position {
  id: string; symbol: string; quantity: number; avg_price: string; last_price: string | null; unrealized_pnl: string | null;
  realized_pnl: string; reconciled_at: string | null; protection?: string; stop_price?: string | null; target_price?: string | null; trail_jump?: string | null; current_stop?: string | null;
}
export interface TradeRow { id: string; symbol: string; side: string; quantity: number; price: string; realized_pnl: string; order_id: string; executed_at: string }
export interface ComplianceInfo {
  target: string; live_trading_enabled: boolean; values: Record<string, unknown>; note: string;
  gate: Record<"manual" | "auto", { allowed: boolean; missing: string[] }>;
}
export const newKey = () => `ui-${crypto.randomUUID().replace(/-/g, "").slice(0, 24)}`;
export const pnlCls = (v: string | null) => (v === null ? "" : Number(v) >= 0 ? "pnl-up" : "pnl-down");
export const PROTECTION_LABEL: Record<string, string> = { pending: "protection pending", active: "protected", target_hit: "target hit", stop_hit: "stop hit", cancelled: "protection cancelled", unprotected: "UNPROTECTED" };
