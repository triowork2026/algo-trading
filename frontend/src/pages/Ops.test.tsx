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

test("Broker Connection explains the simulator and never shows credentials", async () => {
  const { default: BC } = await import("./BrokerConnection");
  vi.spyOn(api, "get").mockResolvedValue({ data: { broker: "zerodha", simulated: true, target: "mock", environment: null, live_trading_enabled: false,
    credentials: { order_client_id: false, order_token: false, feed_client_id: false, feed_token: false },
    capabilities: { protective_orders: true, live_feed: false }, market_feed: null, instruments: 3,
    note: "zerodha runs on the built-in simulator: synthetic data, no connection to that broker." } });
  render(<BC />);
  await waitFor(() => expect(screen.getAllByText(/built-in simulator/).length).toBeGreaterThan(0));
  expect(screen.getByRole("button", { name: "Test connection" })).toBeInTheDocument();
  expect(screen.getAllByText("not set").length).toBe(4);
});

test("Market Watch flags stale and missing prices instead of presenting them as live", async () => {
  const { default: MW } = await import("./MarketWatch");
  vi.spyOn(api, "get").mockImplementation((u: string) => Promise.resolve({ data: u === "/market/watchlist"
    ? { stale_after_s: 10, simulated: false, note: "Prices come from the live market worker.", items: [
      { exchange: "NSE", symbol: "AAA", name: "Aaa", price: "100.5", age_s: 2, stale: false, day_open: "100", day_high: "101", day_low: "99", change: "0.5", change_pct: 0.5 },
      { exchange: "NSE", symbol: "BBB", name: null, price: "50", age_s: 300, stale: true, day_open: null, day_high: null, day_low: null, change: null, change_pct: null },
      { exchange: "BSE", symbol: "CCC", name: null, price: null, age_s: null, stale: true, day_open: null, day_high: null, day_low: null, change: null, change_pct: null }] }
    : [] }));
  render(<MW />);
  await waitFor(() => expect(screen.getByText(/live · 2s/)).toBeInTheDocument());
  expect(screen.getByText(/stale · 300s/)).toBeInTheDocument();
  expect(screen.getByText("no price")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Remove AAA" })).toBeInTheDocument();
});
