import { useCallback, useEffect, useState } from "react";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { ProtectionBadge } from "../components/ProtectionBadge";
import { DataTable, type Column } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";
import { pnlCls, type Position } from "../types/trading";

export default function Positions() {
  const [rows, setRows] = useState<Position[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [exit, setExit] = useState<Position | null>(null);
  const load = useCallback(() => { api.get("/positions").then((r) => { setRows(r.data.items); setError(null); }).catch((e) => setError(errMsg(e))); }, []);
  useEffect(() => { load(); const t = setInterval(load, 10000); return () => clearInterval(t); }, [load]);

  async function doExit() {
    const p = exit; setExit(null); if (!p) return;
    try { const r = await api.post(`/positions/${p.id}/exit`, { confirm: true }); setMsg(`Exit order ${r.data.status}.`); setError(null); } catch (e) { setError(errMsg(e)); }
    load();
  }
  async function reconcile() {
    try { const r = await api.post("/orders/reconcile"); const n = r.data.positions.discrepancies.length; setMsg(n ? `${n} position(s) corrected to match the broker.` : "Positions match the broker."); } catch (e) { setError(errMsg(e)); }
    load();
  }
  const cols: Column<Position>[] = [
    { key: "symbol", header: "Instrument" }, { key: "quantity", header: "Qty" }, { key: "avg_price", header: "Avg price", value: (p) => Number(p.avg_price) },
    { key: "last_price", header: "Last", render: (p) => p.last_price ?? "no feed" },
    { key: "unrealized_pnl", header: "Unrealized", value: (p) => Number(p.unrealized_pnl ?? 0), render: (p) => <span className={pnlCls(p.unrealized_pnl)}>{p.unrealized_pnl ?? "—"}</span> },
    { key: "realized_pnl", header: "Realized", value: (p) => Number(p.realized_pnl), render: (p) => <span className={pnlCls(p.realized_pnl)}>{p.realized_pnl}</span> },
    { key: "protection", header: "Protection", value: (p) => p.protection ?? "none", render: (p) => <ProtectionBadge state={p.protection} stop={p.stop_price} target={p.target_price} trail={p.trail_jump} current={p.current_stop} /> },
    { key: "reconciled_at", header: "Reconciled", render: (p) => (p.reconciled_at ? new Date(p.reconciled_at).toLocaleTimeString() : "never") },
    { key: "act", header: "", render: (p) => <button className="btn btn-sm btn-outline-danger" onClick={() => setExit(p)}>Exit…</button> },
  ];
  return (
    <div>
      <PageHeader title="Positions" subtitle="Open positions. The broker is the source of truth; differences are corrected on reconcile." />
      {error && <div className="alert alert-danger py-2" role="alert">{error}</div>}
      {msg && <div className="alert alert-success py-2">{msg}</div>}
      {(rows ?? []).some((p) => p.protection === "unprotected") && <div className="alert alert-danger py-2" role="alert"><b>UNPROTECTED position(s).</b> The stop-loss/target orders are gone. Exit the position or place a stop in your broker's app.</div>}
      <div className="d-flex justify-content-end mb-2"><button className="btn btn-sm btn-outline-primary" onClick={reconcile}>Reconcile with broker</button></div>
      <div className="card p-3"><DataTable columns={cols} rows={rows} error={rows ? null : error} emptyMessage="No open positions." /></div>
      <ConfirmDialog open={!!exit} title="Exit position" body={`Sell ${exit?.quantity} ${exit?.symbol} at market? Any protective stop-loss/target is cancelled first (the exit is not sent if that cannot be confirmed). This goes through the compliance gate and risk checks.`} confirmLabel="Place exit order" onCancel={() => setExit(null)} onConfirm={doExit} />
    </div>
  );
}
