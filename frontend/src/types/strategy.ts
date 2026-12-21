export const TIMEFRAMES = ["1m", "3m", "5m", "15m", "30m", "1h", "1d"] as const;
export const OPERATORS = [">", "<", ">=", "<=", "==", "crosses_above", "crosses_below"] as const;
export const INDICATORS = ["close", "open", "high", "low", "volume", "ema", "sma", "rsi", "macd", "macd_signal", "macd_hist"] as const;
export const NEEDS_PERIOD = ["ema", "sma", "rsi"];

export interface IndicatorOperand { type: "indicator"; name: string; timeframe: string; period?: number }
export interface ValueOperand { type: "value"; value: number }
export type Operand = IndicatorOperand | ValueOperand;
export interface Condition { left: Operand; operator: string; right: Operand }
export interface ConditionGroup { op: "AND" | "OR"; conditions: Condition[] }

export interface StrategyConfig {
  kind: "visual" | "predefined" | "python";
  name: string; description: string; exchange: "NSE" | "BSE"; symbol: string;
  execution_mode: "paper" | "manual";
  entry: ConditionGroup | null; exit: ConditionGroup | null;
  python_timeframes: string[];
  stop_loss_pct: number | null; target_pct: number | null; trailing_stop_pct?: number | null;
  position_sizing: { mode: "fixed_qty" | "capital_pct"; value: number };
  predefined?: string | null;
}

export interface StrategyRow {
  id: string; name: string; kind: string; execution_mode: string; status: "running" | "paused" | "inactive"; version: number | null;
}

export const newCondition = (): Condition => ({
  left: { type: "indicator", name: "ema", timeframe: "15m", period: 9 }, operator: ">",
  right: { type: "indicator", name: "ema", timeframe: "15m", period: 21 },
});

export const emptyConfig = (): StrategyConfig => ({
  kind: "visual", name: "", description: "", exchange: "NSE", symbol: "", execution_mode: "paper",
  entry: { op: "AND", conditions: [newCondition()] }, exit: null, python_timeframes: [],
  stop_loss_pct: null, target_pct: null, position_sizing: { mode: "fixed_qty", value: 1 },
});

export function errMsg(e: unknown): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => `${x.loc ?? ""}: ${x.msg}`).join("; ");
  if (d && typeof d === "object") {
    const o = d as { message?: string; codes?: string[] };
    return [o.message, o.codes?.length ? `(${o.codes.join(", ")})` : ""].filter(Boolean).join(" ") || "Request blocked";
  }
  return "Request failed";
}
