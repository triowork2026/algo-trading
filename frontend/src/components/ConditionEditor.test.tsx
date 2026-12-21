import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { ConditionGroupEditor } from "./ConditionEditor";
import { newCondition, type ConditionGroup } from "../types/strategy";

let latest: ConditionGroup | null = null;
function Host() {
  const [g, setG] = useState<ConditionGroup | null>({ op: "AND", conditions: [newCondition()] });
  latest = g;
  return <ConditionGroupEditor title="Entry" group={g} onChange={setG} />;
}

test("add/remove conditions, toggle AND/OR, switch right operand to value", () => {
  render(<Host />);
  fireEvent.click(screen.getByText("+ Add condition"));
  expect(latest!.conditions).toHaveLength(2);
  fireEvent.change(screen.getByLabelText("Entry combinator"), { target: { value: "OR" } });
  expect(latest!.op).toBe("OR");
  fireEvent.change(screen.getAllByLabelText("Right type")[0], { target: { value: "value" } });
  expect(latest!.conditions[0].right).toEqual({ type: "value", value: 0 });
  fireEvent.change(screen.getAllByLabelText("Left indicator")[0], { target: { value: "macd" } });
  expect((latest!.conditions[0].left as { period?: number }).period).toBeUndefined();
  fireEvent.click(screen.getAllByLabelText("Remove condition")[1]);
  expect(latest!.conditions).toHaveLength(1);
});
