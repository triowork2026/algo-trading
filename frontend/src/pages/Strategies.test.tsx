import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import Strategies from "./Strategies";

const rows = [
  { id: "1", name: "EMA cross", kind: "visual", execution_mode: "paper", version: 1, status: "inactive" },
  { id: "2", name: "My py strat", kind: "python", execution_mode: "paper", version: 1, status: "inactive" },
];
vi.mock("../services/api", () => ({ api: { get: vi.fn(() => Promise.resolve({ data: { items: rows } })), post: vi.fn() } }));
vi.mock("../hooks/useHealth", () => ({ useHealth: vi.fn() }));
import { useHealth } from "../hooks/useHealth";

test("Python content is hidden when the Python UI is off", async () => {
  vi.mocked(useHealth).mockReturnValue({ health: { python_ui_enabled: false } as never, error: false });
  render(<MemoryRouter><Strategies /></MemoryRouter>);
  await waitFor(() => expect(screen.getByText("EMA cross")).toBeInTheDocument());
  expect(screen.queryByText("My py strat")).toBeNull();
  expect(screen.queryByText("New Python strategy")).toBeNull();
  expect(screen.queryByText(/Python/)).toBeNull();
});

test("Python content is shown when the Python UI is on", async () => {
  vi.mocked(useHealth).mockReturnValue({ health: { python_ui_enabled: true } as never, error: false });
  render(<MemoryRouter><Strategies /></MemoryRouter>);
  await waitFor(() => expect(screen.getByText("My py strat")).toBeInTheDocument());
  expect(screen.getByText("New Python strategy")).toBeInTheDocument();
});
