import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import AppLayout from "./AppLayout";

vi.mock("../contexts/AuthContext", () => ({ useAuth: () => ({ email: "a@b.c", logout: vi.fn() }) }));
vi.mock("../hooks/useHealth", () => ({ useHealth: () => ({ health: { demo_mode: false }, error: null }) }));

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
