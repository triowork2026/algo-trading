import { PageHeader } from "../components/PageHeader";
import { useEffect, useState } from "react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { DataTable, type Column } from "../components/DataTable";
import { api } from "../services/api";
import { errMsg, type StrategyRow } from "../types/strategy";

interface BtTrade { entry_ts: string; exit_ts: string; qty: number; entry_price: string; exit_price: string; costs: string; pnl: string; exit_reason: string }
interface Result {
  id: string; params: { symbol: string; strategy: string; version: number };
  metrics: Record<string, string | number | boolean | null | string[] | BtTrade[]> & { trades: BtTrade[]; warnings: string[] };
  equity_curve: [string, string][];
}

const fmt = (v: unknown) => (typeof v === "number" ? v.toFixed(2) : v === null || v === undefined ? "n/a" : String(v));

export default function Backtesting() {
  const [strategies, setStrategies] = useState<StrategyRow[]>([]);
  const [f, setF] = useState({ strategy_id: "", start: "2026-01-05", end: "2026-01-16", initial_capital: "100000", slippage_bps: "5", brokerage_flat: "0" });
  const [res, setRes] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => { api.get("/strategies", { params: { page_size: 100 } }).then((r) => setStrategies(r.data.items.filter((s: StrategyRow) => s.kind !== "python"))).catch((e) => setError(errMsg(e))); }, []);

  async function run() {
    setBusy(true); setError(null); setRes(null);
    try {
      const r = await api.post<Result>("/backtesting/run", { strategy_id: f.strategy_id, start: f.start, end: f.end,
        initial_capital: Number(f.initial_capital), slippage_bps: Number(f.slippage_bps), brokerage_flat: Number(f.brokerage_flat) });
      setRes(r.data);
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  const m = res?.metrics;
  const tradeCols: Column<BtTrade>[] = [
    { key: "entry_ts", header: "Entry", render: (t) => new Date(t.entry_ts).toLocaleString() }, { key: "exit_ts", header: "Exit", render: (t) => new Date(t.exit_ts).toLocaleString() },
    { key: "qty", header: "Qty" }, { key: "entry_price", header: "Entry px", value: (t) => Number(t.entry_price), render: (t) => Number(t.entry_price).toFixed(2) },
    { key: "exit_price", header: "Exit px", value: (t) => Number(t.exit_price), render: (t) => Number(t.exit_price).toFixed(2) },
    { key: "costs", header: "Costs", value: (t) => Number(t.costs), render: (t) => Number(t.costs).toFixed(2) },
    { key: "pnl", header: "Net P&L", value: (t) => Number(t.pnl), render: (t) => <span className={Number(t.pnl) >= 0 ? "pnl-up" : "pnl-down"}>{Number(t.pnl).toFixed(2)}</span> },
    { key: "exit_reason", header: "Exit reason" },
  ];
  const stat = (label: string, v: unknown) => <div className="col-6 col-md-3 col-xl-2" key={label}><div className="card stat-card"><div className="label">{label}</div><div className="value fs-5">{fmt(v)}</div></div></div>;

  return (
    <div>
      <PageHeader title="Backtesting" subtitle="Replay a strategy over historical data with realistic costs." />
      <div className="alert alert-warning py-2 small">Historical simulation only — not real trading and not indicative of future results. Fills happen at the next candle's open with slippage and costs. Default cost rates are illustrative; set them from your broker contract note.</div>
      {error && <div className="alert alert-danger py-2" role="alert">{error}</div>}
      <div className="card p-3 mb-3"><div className="row g-2">
        <div className="col-md-4"><label className="form-label" htmlFor="bt-s">Strategy</label>
          <select id="bt-s" className="form-select" value={f.strategy_id} onChange={(e) => setF({ ...f, strategy_id: e.target.value })}>
            <option value="">Select…</option>{strategies.map((s) => <option key={s.id} value={s.id}>{s.name} (v{s.version})</option>)}</select></div>
        <div className="col-md-2"><label className="form-label" htmlFor="bt-a">From</label><input id="bt-a" type="date" className="form-control" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></div>
        <div className="col-md-2"><label className="form-label" htmlFor="bt-b">To (max 30 days)</label><input id="bt-b" type="date" className="form-control" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></div>
        <div className="col-md-2"><label className="form-label" htmlFor="bt-c">Initial capital (₹)</label><input id="bt-c" type="number" className="form-control" value={f.initial_capital} onChange={(e) => setF({ ...f, initial_capital: e.target.value })} /></div>
        <div className="col-md-1"><label className="form-label" htmlFor="bt-sl">Slip bps</label><input id="bt-sl" type="number" className="form-control" value={f.slippage_bps} onChange={(e) => setF({ ...f, slippage_bps: e.target.value })} /></div>
        <div className="col-md-1"><label className="form-label" htmlFor="bt-br">Brk ₹/order</label><input id="bt-br" type="number" className="form-control" value={f.brokerage_flat} onChange={(e) => setF({ ...f, brokerage_flat: e.target.value })} /></div>
      </div><div className="mt-3"><button className="btn btn-primary" disabled={busy || !f.strategy_id} onClick={run}>{busy ? "Running…" : "Run backtest"}</button></div></div>

      {res && m && (<>
        {m.is_demo_data && <div className="alert alert-warning py-2">DEMO DATA: this run used the mock broker's synthetic prices, not real market data.</div>}
        <div className="row g-2 mb-3">
          {stat("Total trades", m.total_trades)}{stat("Winning", m.winning_trades)}{stat("Losing", m.losing_trades)}{stat("Win rate %", m.win_rate_pct)}
          {stat("Net P&L", m.net_pnl)}{stat("Gross profit", m.gross_profit)}{stat("Gross loss", m.gross_loss)}{stat("Profit factor", m.profit_factor)}
          {stat("Avg profit", m.avg_profit)}{stat("Avg loss", m.avg_loss)}{stat("Max drawdown", m.max_drawdown)}{stat("Total costs", m.total_costs)}
        </div>
        <div className="card p-3 mb-3"><h6>Equity curve</h6>
          <div style={{ height: 280 }}><ResponsiveContainer><LineChart data={res.equity_curve.map(([t, e]) => ({ t: new Date(t).toLocaleDateString(), equity: Number(e) }))}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--at-border)" /><XAxis dataKey="t" stroke="var(--at-muted)" minTickGap={40} /><YAxis stroke="var(--at-muted)" domain={["auto", "auto"]} width={70} />
            <Tooltip contentStyle={{ background: "var(--at-surface)", border: "1px solid var(--at-border)" }} /><Line type="monotone" dataKey="equity" stroke="var(--at-accent)" dot={false} strokeWidth={2} /></LineChart></ResponsiveContainer></div></div>
        {m.warnings.length > 0 && <details className="mb-3 small"><summary>{m.warnings.length} warning(s)</summary><ul>{m.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></details>}
        <div className="card p-3"><h6>Trades</h6><DataTable columns={tradeCols} rows={m.trades} emptyMessage="The strategy produced no trades in this period." /></div>
      </>)}
    </div>
  );
}
