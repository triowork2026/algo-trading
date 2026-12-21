import { fireEvent, render, screen } from "@testing-library/react";
import { ThemePicker } from "../components/ThemePicker";
import { ThemeProvider } from "./ThemeContext";

test("picking a theme sets attributes and persists", () => {
  render(<ThemeProvider><ThemePicker /></ThemeProvider>);
  fireEvent.click(screen.getByRole("button", { name: /dark/i }));
  fireEvent.click(screen.getByLabelText("Light"));
  expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  expect(document.documentElement.getAttribute("data-bs-theme")).toBe("light");
  expect(localStorage.getItem("theme")).toBe("light");
  fireEvent.click(screen.getByRole("button", { name: /light/i }));
  fireEvent.click(screen.getByLabelText("Terminal Green"));
  expect(document.documentElement.getAttribute("data-bs-theme")).toBe("dark");
});
