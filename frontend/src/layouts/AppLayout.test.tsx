import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import AppLayout from "./AppLayout";

vi.mock("../contexts/AuthContext", () => ({ useAuth: () => ({ email: "a@b.c", logout: vi.fn() }) }));
vi.mock("../hooks/useHealth", () => ({ useHealth: vi.fn(() => ({ health: { demo_mode: false }, error: null })) }));

test("sidebar collapses to icons, keeps labels accessible, and remembers the choice", () => {
  localStorage.clear();
  const { container } = render(<MemoryRouter><AppLayout /></MemoryRouter>);
  const nav = container.querySelector(".sidebar")!;
  expect(nav.classList.contains("collapsed")).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
  expect(nav.classList.contains("collapsed")).toBe(true);
  expect(localStorage.getItem("sidebar-collapsed")).toBe("1");
  expect(screen.getByRole("link", { name: "Orders" })).toHaveAttribute("title", "Orders");   // tooltip + accessible name when text is hidden
  fireEvent.click(screen.getByRole("button", { name: "Expand sidebar" }));
  expect(nav.classList.contains("collapsed")).toBe(false);
});

test("collapsed state is restored on load", () => {
  localStorage.setItem("sidebar-collapsed", "1");
  const { container } = render(<MemoryRouter><AppLayout /></MemoryRouter>);
  expect(container.querySelector(".sidebar")!.classList.contains("collapsed")).toBe(true);
});

test("Python editor link is hidden unless the server enables the Python UI", async () => {
  const { useHealth } = await import("../hooks/useHealth");
  const mocked = vi.mocked(useHealth);
  mocked.mockReturnValue({ health: { demo_mode: false, python_ui_enabled: false } as never, error: false });
  const { unmount } = render(<MemoryRouter><AppLayout /></MemoryRouter>);
  expect(screen.queryByRole("link", { name: "Python Strategy Editor" })).toBeNull();
  expect(screen.getByRole("link", { name: "Strategy Builder" })).toBeInTheDocument();
  unmount();
  mocked.mockReturnValue({ health: { demo_mode: false, python_ui_enabled: true } as never, error: false });
  render(<MemoryRouter><AppLayout /></MemoryRouter>);
  expect(screen.getByRole("link", { name: "Python Strategy Editor" })).toBeInTheDocument();
});
