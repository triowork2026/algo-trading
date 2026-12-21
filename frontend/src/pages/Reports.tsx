import { useCallback, useEffect, useState } from "react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { DataTable, type Column } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";
import { pnlCls } from "../types/trading";

interface Sym { symbol: string; trades: number; quantity: number; realized_pnl: string }
interface Summary {
  from: string; to: string; note: string; is_demo_data: boolean; trades: number; turnover: string; realized_pnl: string; wins: number; losses: number;
  win_rate_pct: number | null; orders_by_status: Record<string, number>; daily: { date: string; pnl: string; cumulative: string }[]; by_symbol: Sym[];
}
const iso = (d: Date) => d.toISOString().slice(0, 10);

export default function Reports() {
  const [to, setTo] = useState(iso(new Date()));
  const [from, setFrom] = useState(iso(new Date(Date.now() - 29 * 864e5)));
  const [s, setS] = useState<Summary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    setError(null);
    api.get("/reports/summary", { params: { from, to } }).then((r) => setS(r.data)).catch((e) => setError(errMsg(e)));
  }, [from, to]);
  useEffect(load, [load]);

  const cols: Column<Sym>[] = [
    { key: "symbol", header: "Instrument" }, { key: "trades", header: "Fills" }, { key: "quantity", header: "Qty traded" },
    { key: "realized_pnl", header: "Realized P&L (gross)", value: (r) => Number(r.realized_pnl), render: (r) => <span className={pnlCls(r.realized_pnl)}>{r.realized_pnl}</span> },
  ];
  const card = (l: string, v: string, cls = "") => <div className="col-md-3 col-6"><div className="card stat-card"><div className="label">{l}</div><div className={`value ${cls}`}>{v}</div></div></div>;
  const q = `from=${from}&to=${to}`;
  return (
    <div>
      <PageHeader title="Reports" subtitle="Performance and activity from broker-reported fills. Exports are CSV." />
      {s?.is_demo_data && <div className="alert alert-warning py-2 small">Demo data: these figures come from the mock broker and are not real results.</div>}
      {error && <div className="alert alert-danger py-2" role="alert">{error}</div>}
      <div className="card p-3 mb-3"><div className="row g-2 align-items-end">
        <div className="col-auto"><label className="form-label" htmlFor="rf">From</label><input id="rf" type="date" className="form-control" value={from} max={to} onChange={(e) => setFrom(e.target.value)} /></div>
        <div className="col-auto"><label className="form-label" htmlFor="rt">To</label><input id="rt" type="date" className="form-control" value={to} onChange={(e) => setTo(e.target.value)} /></div>
        <div className="col-auto ms-auto d-flex gap-2">
          <a className="btn btn-outline-secondary" href={`/api/v1/reports/trades.csv?${q}`}>Export trades CSV</a>
          <a className="btn btn-outline-secondary" href={`/api/v1/reports/orders.csv?${q}`}>Export orders CSV</a></div>
      </div></div>
      {s && <>
        <div className="row g-3 mb-3">
          {card("Fills", String(s.trades))}{card("Turnover (₹)", s.turnover)}
          {card("Realized P&L (gross)", s.realized_pnl, pnlCls(s.realized_pnl))}{card("Win rate", s.win_rate_pct === null ? "n/a" : `${s.win_rate_pct}% (${s.wins}W/${s.losses}L)`)}
        </div>
        <div className="small text-secondary mb-3">{s.note}</div>
        <div className="card p-3 mb-3"><h6>Cumulative realized P&L</h6>
          {s.daily.length === 0 ? <div className="small text-secondary">No fills in this range.</div> : (
            <div style={{ height: 240 }}><ResponsiveContainer><LineChart data={s.daily.map((d) => ({ date: d.date, cumulative: Number(d.cumulative) }))}>
              <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="date" /><YAxis /><Tooltip /><Line type="monotone" dataKey="cumulative" dot={false} stroke="var(--at-primary, #4f46e5)" /></LineChart></ResponsiveContainer></div>)}
        </div>
        <div className="card p-3 mb-3"><h6>Orders by status</h6>
          <div className="d-flex gap-3 flex-wrap small">{Object.keys(s.orders_by_status).length === 0 ? "No orders in this range." : Object.entries(s.orders_by_status).map(([k, v]) => <span key={k}><b>{v}</b> {k}</span>)}</div></div>
        <div className="card p-3"><h6>By instrument</h6><DataTable columns={cols} rows={s.by_symbol} emptyMessage="No fills in this range." /></div>
      </>}
    </div>
  );
}
