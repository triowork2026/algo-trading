import { INDICATORS, NEEDS_PERIOD, OPERATORS, TIMEFRAMES, newCondition, type Condition, type ConditionGroup, type Operand } from "../types/strategy";

function OperandEditor({ value, onChange, allowValue, label }: { value: Operand; onChange: (o: Operand) => void; allowValue: boolean; label: string }) {
  const isVal = value.type === "value";
  return (
    <div className="d-flex gap-1 align-items-center flex-wrap" role="group" aria-label={label}>
      {allowValue && (
        <select className="form-select form-select-sm w-auto" aria-label={`${label} type`} value={value.type}
          onChange={(e) => onChange(e.target.value === "value" ? { type: "value", value: 0 } : { type: "indicator", name: "close", timeframe: "5m" })}>
          <option value="indicator">Indicator</option><option value="value">Value</option>
        </select>)}
      {isVal ? (
        <input type="number" className="form-control form-control-sm" style={{ width: 90 }} aria-label={`${label} value`}
          value={value.value} onChange={(e) => onChange({ type: "value", value: Number(e.target.value) })} />
      ) : (
        <>
          <select className="form-select form-select-sm w-auto" aria-label={`${label} indicator`} value={value.name}
            onChange={(e) => {
              const name = e.target.value;
              const next = { type: "indicator" as const, name, timeframe: value.timeframe, period: NEEDS_PERIOD.includes(name) ? value.period ?? 14 : undefined };
              onChange(next);
            }}>
            {INDICATORS.map((i) => <option key={i} value={i}>{i.toUpperCase()}</option>)}
          </select>
          {NEEDS_PERIOD.includes(value.name) && (
            <input type="number" min={2} max={500} className="form-control form-control-sm" style={{ width: 70 }} aria-label={`${label} period`}
              value={value.period ?? ""} onChange={(e) => onChange({ ...value, period: Number(e.target.value) })} />)}
          <select className="form-select form-select-sm w-auto" aria-label={`${label} timeframe`} value={value.timeframe}
            onChange={(e) => onChange({ ...value, timeframe: e.target.value })}>
            {TIMEFRAMES.map((t) => <option key={t}>{t}</option>)}
          </select>
        </>)}
    </div>
  );
}

interface Props { title: string; group: ConditionGroup | null; onChange: (g: ConditionGroup | null) => void; optional?: boolean }

export function ConditionGroupEditor({ title, group, onChange, optional }: Props) {
  if (!group) {
    return (
      <div className="card p-3 mb-3"><h6>{title}</h6>
        <div><button type="button" className="btn btn-sm btn-outline-primary" onClick={() => onChange({ op: "AND", conditions: [newCondition()] })}>Add {title.toLowerCase()} rules</button></div>
      </div>);
  }
  const setCond = (i: number, c: Condition) => onChange({ ...group, conditions: group.conditions.map((x, j) => (j === i ? c : x)) });
  return (
    <div className="card p-3 mb-3">
      <div className="d-flex justify-content-between align-items-center mb-2">
        <h6 className="m-0">{title}</h6>
        <div className="d-flex gap-2 align-items-center">
          <span className="small text-secondary">Combine with</span>
          <select className="form-select form-select-sm w-auto" aria-label={`${title} combinator`} value={group.op}
            onChange={(e) => onChange({ ...group, op: e.target.value as "AND" | "OR" })}><option>AND</option><option>OR</option></select>
          {optional && <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => onChange(null)}>Remove</button>}
        </div>
      </div>
      {group.conditions.map((c, i) => (
        <div key={i} className="d-flex gap-2 align-items-center flex-wrap mb-2 pb-2 border-bottom" data-testid={`${title}-cond-${i}`}>
          <span className="badge text-bg-secondary">{i === 0 ? "IF" : group.op}</span>
          <OperandEditor label="Left" allowValue={false} value={c.left} onChange={(left) => setCond(i, { ...c, left })} />
          <select className="form-select form-select-sm w-auto" aria-label="Operator" value={c.operator}
            onChange={(e) => setCond(i, { ...c, operator: e.target.value })}>
            {OPERATORS.map((o) => <option key={o} value={o}>{o.replace("_", " ")}</option>)}
          </select>
          <OperandEditor label="Right" allowValue value={c.right} onChange={(right) => setCond(i, { ...c, right })} />
          <button type="button" className="btn btn-sm btn-outline-danger" aria-label="Remove condition" disabled={group.conditions.length === 1}
            onClick={() => onChange({ ...group, conditions: group.conditions.filter((_, j) => j !== i) })}>✕</button>
        </div>))}
      <div><button type="button" className="btn btn-sm btn-outline-primary" onClick={() => onChange({ ...group, conditions: [...group.conditions, newCondition()] })}>+ Add condition</button></div>
    </div>
  );
}
