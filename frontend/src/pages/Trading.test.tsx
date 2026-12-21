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

test("Live Trading never silently drops a lone stop-loss: ordering is disabled until both levels are set", async () => {
  vi.spyOn(api, "get").mockImplementation((url: string) => Promise.resolve({ data: url === "/compliance"
    ? { target: "mock", live_trading_enabled: false, values: {}, note: "", gate: { manual: { allowed: true, missing: [] }, auto: { allowed: true, missing: [] } } }
    : { items: [], total: 0 } }));
  const { default: LT } = await import("./LiveTrading");
  const { fireEvent } = await import("@testing-library/react");
  render(<LT />);
  await waitFor(() => expect(screen.getByLabelText("Stop-loss price")).toBeInTheDocument());
  fireEvent.change(screen.getByLabelText("Symbol"), { target: { value: "DEMOA" } });
  fireEvent.change(screen.getByLabelText("Stop-loss price"), { target: { value: "95" } });
  expect(screen.getByText(/Enter both a stop-loss and a target/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Preview" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Target price"), { target: { value: "110" } });
  expect(screen.getByRole("button", { name: "Preview" })).toBeEnabled();
});

test("Positions flags UNPROTECTED loudly", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ data: { items: [{ id: "1", symbol: "NSE:DEMOA", quantity: 10, avg_price: "100", last_price: "99", unrealized_pnl: "-10",
    realized_pnl: "0", reconciled_at: null, protection: "unprotected", stop_price: "95", target_price: "110" }] } });
  const { default: P } = await import("./Positions");
  render(<P />);
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/UNPROTECTED/));
});

test("Live Trading: trailing step is only available with both stop-loss and target, and is sent with the preview", async () => {
  vi.spyOn(api, "get").mockImplementation((url: string) => Promise.resolve({ data: url === "/compliance"
    ? { target: "mock", live_trading_enabled: false, values: {}, note: "", gate: { manual: { allowed: true, missing: [] }, auto: { allowed: true, missing: [] } } }
    : { items: [], total: 0 } }));
  const post = vi.spyOn(api, "post").mockResolvedValue({ data: { target: "mock", gate: { allowed: true, missing: [] }, risk: { approved: true, violations: [] },
    reference_price: "100", price_known: true, price_age_s: 1, can_submit: true } });
  const { fireEvent } = await import("@testing-library/react");
  render(<LiveTrading />);
  const trail = await screen.findByLabelText("Trailing step (₹)");
  expect(trail).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Symbol"), { target: { value: "DEMOA" } });
  fireEvent.change(screen.getByLabelText("Stop-loss price"), { target: { value: "95" } });
  expect(trail).toBeDisabled();                                   // a stop alone is not enough
  fireEvent.change(screen.getByLabelText("Target price"), { target: { value: "110" } });
  expect(trail).toBeEnabled();
  fireEvent.change(trail, { target: { value: "2" } });
  fireEvent.click(screen.getByRole("button", { name: "Preview" }));
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect(post.mock.calls[0][0]).toBe("/orders/preview");
  expect(post.mock.calls[0][1]).toMatchObject({ stop_price: "95", target_price: "110", trail_jump: "2" });
});
