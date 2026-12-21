import { render, screen, waitFor } from "@testing-library/react";
import { vi } from "vitest";
import SystemMonitoring from "./SystemMonitoring";
import Reports from "./Reports";
import { api } from "../services/api";

afterEach(() => vi.restoreAllMocks());

test("System page surfaces alerts instead of claiming everything is fine", async () => {
  vi.spyOn(api, "get").mockImplementation((u: string) => Promise.resolve({ data: u === "/system/status"
    ? { database: true, broker: "dhan", target: "sandbox", demo_mode: false, live_trading_enabled: false, kill_switch: false, workers: {},
        orders: { active: 0, unknown: 2 }, price_feed: { instruments_with_price: 0, freshest_age_s: null }, warnings_24h: 0, active_strategies: 0,
        alerts: ["2 order(s) with UNKNOWN outcome need operator review"] }
    : { items: [], total: 0 } }));
  render(<SystemMonitoring />);
  await waitFor(() => expect(screen.getByText(/Needs attention/)).toBeInTheDocument());
  expect(screen.getByText(/UNKNOWN outcome need operator review/)).toBeInTheDocument();
  expect(screen.getByText(/No live market feed is connected/)).toBeInTheDocument();
});

test("Reports labels demo data and gross P&L", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ data: { from: "a", to: "b", note: "Realized P&L is gross: before brokerage", is_demo_data: true, trades: 0, turnover: "0",
    realized_pnl: "0", wins: 0, losses: 0, win_rate_pct: null, orders_by_status: {}, daily: [], by_symbol: [] } });
  render(<Reports />);
  await waitFor(() => expect(screen.getByText(/Demo data/)).toBeInTheDocument());
  expect(screen.getByText(/gross: before brokerage/)).toBeInTheDocument();
});
