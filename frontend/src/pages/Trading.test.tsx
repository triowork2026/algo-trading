import { render, screen, waitFor } from "@testing-library/react";
import { vi } from "vitest";
import Orders from "./Orders";
import LiveTrading from "./LiveTrading";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";

afterEach(() => vi.restoreAllMocks());

test("Orders warns that UNKNOWN orders were not re-sent and offers resolution", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ data: { target: "mock", total: 1, items: [
    { id: "1", symbol: "NSE:DEMOA", side: "BUY", type: "MARKET", quantity: 10, filled_quantity: 0, price: null, avg_fill_price: null,
      status: "UNKNOWN", broker_order_id: null, created_at: null, needs_attention: true }] } });
  render(<Orders />);
  await waitFor(() => expect(screen.getByText(/NOT|not/, { selector: "b" })).toBeInTheDocument());
  expect(screen.getByRole("button", { name: "Resolve…" })).toBeInTheDocument();
  expect(screen.getByText(/no real money moves/i)).toBeInTheDocument();
});

test("Live Trading disables placing an order until a passing preview exists", async () => {
  vi.spyOn(api, "get").mockImplementation((url: string) => Promise.resolve({ data: url === "/compliance"
    ? { target: "production", live_trading_enabled: false, values: {}, note: "", gate: { manual: { allowed: false, missing: ["live trading flag off"] }, auto: { allowed: false, missing: [] } } }
    : { items: [], total: 0 } }));
  render(<LiveTrading />);
  await waitFor(() => expect(screen.getByText(/Manual live orders are blocked/)).toBeInTheDocument());
  expect(screen.getByText(/LIVE PRODUCTION/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Place order…" })).toBeDisabled();
});

test("errMsg renders structured block reasons", () => {
  expect(errMsg({ response: { data: { detail: { message: "risk blocked", codes: ["QTY_LIMIT"] } } } })).toBe("risk blocked (QTY_LIMIT)");
});
