import { PageHeader } from "../components/PageHeader";
import { useEffect, useState } from "react";
import { DataTable, type Column } from "../components/DataTable";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";

interface Trade { id: string; symbol: string; side: string; quantity: number; entry_price: string; exit_price: string | null; pnl: string | null; status: string; opened_at: string; closed_at: string | null }
interface Summary { open_trades: number; closed_trades: number; realized_pnl: string; win_rate_pct: number }

const pnlCls = (v: string | null) => (v === null ? "" : Number(v) >= 0 ? "pnl-up" : "pnl-down");

export default function PaperTrading() {
  const [sum, setSum] = useState<Summary | null>(null);
  const [rows, setRows] = useState<Trade[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.get("/paper-trading/summary").then((r) => setSum(r.data)).catch((e) => setError(errMsg(e)));
    api.get("/paper-trading/trades", { params: { page_size: 100 } }).then((r) => setRows(r.data.items)).catch((e) => setError(errMsg(e)));
  }, []);
  const cols: Column<Trade>[] = [
    { key: "symbol", header: "Instrument" }, { key: "side", header: "Side" }, { key: "quantity", header: "Qty" },
    { key: "entry_price", header: "Entry", value: (t) => Number(t.entry_price) }, { key: "exit_price", header: "Exit", value: (t) => Number(t.exit_price ?? 0), render: (t) => t.exit_price ?? "—" },
    { key: "pnl", header: "P&L (net)", value: (t) => Number(t.pnl ?? 0), render: (t) => <span className={pnlCls(t.pnl)}>{t.pnl ?? "—"}</span> },
    { key: "status", header: "Status" }, { key: "opened_at", header: "Opened", render: (t) => new Date(t.opened_at).toLocaleString() },
  ];
  const card = (label: string, value: string) => <div className="col-md-3"><div className="card stat-card"><div className="label">{label}</div><div className="value">{value}</div></div></div>;
  return (
    <div>
      <PageHeader title="Paper Trading" subtitle="Simulated execution with a separate trade ledger." />
      <div className="alert alert-info py-2 small">Simulated trades only. No orders are ever sent to a broker from this page or mode. Paper trades are stored separately from live records.</div>
      <div className="row g-3 mb-3">
        {card("Open trades", sum ? String(sum.open_trades) : "…")}{card("Closed trades", sum ? String(sum.closed_trades) : "…")}
        {card("Realized P&L (net)", sum ? sum.realized_pnl : "…")}{card("Win rate", sum ? `${sum.win_rate_pct.toFixed(1)}%` : "…")}
      </div>
      <div className="card p-3"><DataTable columns={cols} rows={rows} error={error} emptyMessage="No paper trades yet. Activate a strategy in paper mode while the market feed is running." /></div>
    </div>
  );
}
