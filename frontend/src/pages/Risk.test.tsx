import { render, screen, waitFor } from "@testing-library/react";
import { vi } from "vitest";
import Risk from "./Risk";
import { api } from "../services/api";

test("shows fail-closed warning and kill switch control when limits are unconfigured", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ data: { max_capital: "0", max_order_value: "0", max_daily_loss: "0", max_exposure: "0",
    max_open_positions: 0, max_quantity: 0, stale_price_seconds: 10, session_start: "09:20", session_end: "15:15",
    allowed_instruments: null, kill_switch: false, unconfigured: ["max_capital"] } });
  render(<Risk />);
  await waitFor(() => expect(screen.getByText(/Limits not configured/)).toBeInTheDocument());
  expect(screen.getByRole("button", { name: "Activate kill switch" })).toBeInTheDocument();
});
