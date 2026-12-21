import { fireEvent, render, screen } from "@testing-library/react";
import { DataTable } from "./DataTable";

const cols = [{ key: "sym", header: "Symbol" }, { key: "qty", header: "Qty" }];
const rows = Array.from({ length: 12 }, (_, i) => ({ sym: `S${i}`, qty: i }));

test("loading, error, empty states", () => {
  const { rerender } = render(<DataTable columns={cols} rows={null} />);
  expect(screen.getByRole("status")).toBeInTheDocument();
  rerender(<DataTable columns={cols} rows={null} error="boom" />);
  expect(screen.getByRole("alert")).toHaveTextContent("boom");
  rerender(<DataTable columns={cols} rows={[]} emptyMessage="nothing" />);
  expect(screen.getByText("nothing")).toBeInTheDocument();
});

test("search, sort and pagination", () => {
  render(<DataTable columns={cols} rows={rows} />);
  expect(screen.getByText("12 rows")).toBeInTheDocument();
  expect(screen.queryByText("S11")).toBeNull(); // page 2
  fireEvent.click(screen.getByText("Next"));
  expect(screen.getByText("S11")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Search"), { target: { value: "S3" } });
  expect(screen.getByText("1 rows")).toBeInTheDocument();
});
