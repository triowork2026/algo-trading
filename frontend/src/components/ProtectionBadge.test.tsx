import { render, screen } from "@testing-library/react";
import { ProtectionBadge } from "./ProtectionBadge";

test("shows the live (trailed) stop and marks it as trailing", () => {
  render(<ProtectionBadge state="active" stop="95" target="110" trail="1" current="103" />);
  const b = screen.getByText(/SL 103 \(trailing\) \/ TP 110/);
  expect(b).toBeInTheDocument();
});

test("a fixed stop shows the placed stop without the trailing marker", () => {
  render(<ProtectionBadge state="active" stop="95" target="110" />);
  expect(screen.getByText(/SL 95 \/ TP 110/)).toBeInTheDocument();
  expect(screen.queryByText(/trailing/)).toBeNull();
});
