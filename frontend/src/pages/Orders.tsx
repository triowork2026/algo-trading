import { useCallback, useEffect, useState } from "react";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { DataTable, type Column } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { TargetBadge } from "../components/TargetBadge";
import { ProtectionBadge } from "../components/ProtectionBadge";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";
import type { Order } from "../types/trading";

const ACTIVE = ["PENDING", "SUBMITTED", "OPEN", "PARTIAL", "UNKNOWN"];

export default function Orders() {
  const [rows, setRows] = useState<Order[] | null>(null);
  const [target, setTarget] = useState<string>();
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [dlg, setDlg] = useState<{ kind: "cancel" | "not_placed" | "placed"; o: Order } | null>(null);
  const [boid, setBoid] = useState("");

  const load = useCallback(() => {
    api.get("/orders", { params: { page_size: 100 } }).then((r) => { setRows(r.data.items); setTarget(r.data.target); setError(null); })
      .catch((e) => setError(errMsg(e)));
  }, []);
  useEffect(() => { load(); const t = setInterval(load, 10000); return () => clearInterval(t); }, [load]);

  async function act(fn: () => Promise<unknown>, ok: string) {
    setBusy(true); setMsg(null); setError(null);
    try { await fn(); setMsg(ok); } catch (e) { setError(errMsg(e)); } finally { setBusy(false); load(); }
  }
  const confirm = () => {
    if (!dlg) return; const { kind, o } = dlg; setDlg(null);
    if (kind === "cancel") return act(() => api.post(`/orders/${o.id}/cancel`), "Cancel requested; status refreshed from the broker.");
    return act(() => api.post(`/orders/${o.id}/resolve`, { outcome: kind, broker_order_id: kind === "placed" ? boid : undefined, confirm: true }), "Order resolved.");
  };

  const cols: Column<Order>[] = [
    { key: "created_at", header: "Created", render: (o) => (o.created_at ? new Date(o.created_at).toLocaleString() : "—") },
    { key: "symbol", header: "Instrument" }, { key: "side", header: "Side" }, { key: "type", header: "Type" },
    { key: "quantity", header: "Qty", render: (o) => `${o.filled_quantity}/${o.quantity}` },
    { key: "price", header: "Price", render: (o) => o.avg_fill_price ?? o.price ?? "MKT" },
    { key: "status", header: "Status", render: (o) => <span className={`badge text-bg-${o.status === "FILLED" ? "success" : o.needs_attention ? "danger" : ["REJECTED", "CANCELLED"].includes(o.status) ? "secondary" : "info"}`}>{o.status}</span> },
    { key: "protection", header: "Protection", value: (o) => o.protection ?? "none", render: (o) => <ProtectionBadge state={o.protection} stop={o.stop_price} target={o.target_price} trail={o.trail_jump} current={o.current_stop} /> },
    { key: "act", header: "", render: (o) => !ACTIVE.includes(o.status) ? null : o.status === "UNKNOWN" ? (
      <button className="btn btn-sm btn-outline-danger" disabled={busy} onClick={() => { setBoid(""); setDlg({ kind: "not_placed", o }); }}>Resolve…</button>
    ) : (
      <span className="d-inline-flex gap-1">
        <button className="btn btn-sm btn-outline-secondary" disabled={busy} onClick={() => act(() => api.post(`/orders/${o.id}/sync`), "Status refreshed from broker.")}>Refresh</button>
        <button className="btn btn-sm btn-outline-danger" disabled={busy} onClick={() => setDlg({ kind: "cancel", o })}>Cancel</button>
      </span>) },
  ];
  const unknown = (rows ?? []).filter((o) => o.needs_attention);
  return (
    <div>
      <PageHeader title="Orders" subtitle="Every order sent to the broker, with its reconciled status." />
      <TargetBadge target={target} />
      {error && <div className="alert alert-danger py-2" role="alert">{error}</div>}
      {msg && <div className="alert alert-success py-2">{msg}</div>}
      {(rows ?? []).some((o) => o.protection === "unprotected") && <div className="alert alert-danger py-2" role="alert">
        <b>UNPROTECTED position:</b> a protective stop-loss/target was lost or an exit failed after the legs were cancelled. Place a stop yourself in your broker's app or exit the position now.</div>}
      {unknown.length > 0 && <div className="alert alert-warning py-2">
        {unknown.length} order(s) have an UNKNOWN outcome (the broker did not confirm). They were <b>not</b> re-sent. Check your broker's own order screen, then resolve each one here.</div>}
      <div className="d-flex justify-content-end mb-2"><button className="btn btn-sm btn-outline-primary" disabled={busy}
        onClick={() => act(() => api.post("/orders/reconcile"), "Reconciled orders and positions with the broker.")}>Reconcile with broker</button></div>
      <div className="card p-3"><DataTable columns={cols} rows={rows} error={rows ? null : error} emptyMessage="No orders yet." /></div>
      <ConfirmDialog open={dlg?.kind === "cancel"} title="Cancel order" body={`Cancel ${dlg?.o.side} ${dlg?.o.quantity} ${dlg?.o.symbol}?`} confirmLabel="Cancel order" onCancel={() => setDlg(null)} onConfirm={confirm} />
      {dlg && dlg.kind !== "cancel" && (
        <div className="modal d-block modal-backdrop-soft" role="dialog" aria-modal="true"><div className="modal-dialog modal-dialog-centered"><div className="modal-content fade-in">
          <div className="modal-header"><h5 className="modal-title">Resolve UNKNOWN order</h5></div>
          <div className="modal-body">
            <p className="small">{dlg.o.side} {dlg.o.quantity} {dlg.o.symbol}. Look in your broker's app/console first. Do not guess: a wrong answer can duplicate or hide a real order.</p>
            <div className="form-check"><input className="form-check-input" type="radio" id="np" checked={dlg.kind === "not_placed"} onChange={() => setDlg({ ...dlg, kind: "not_placed" })} /><label className="form-check-label" htmlFor="np">The broker has no such order (it was never placed)</label></div>
            <div className="form-check"><input className="form-check-input" type="radio" id="pl" checked={dlg.kind === "placed"} onChange={() => setDlg({ ...dlg, kind: "placed" })} /><label className="form-check-label" htmlFor="pl">The order exists at the broker</label></div>
            {dlg.kind === "placed" && <input className="form-control mt-2" placeholder="Broker order id" aria-label="Broker order id" value={boid} onChange={(e) => setBoid(e.target.value)} />}
          </div>
          <div className="modal-footer"><button className="btn btn-outline-secondary" onClick={() => setDlg(null)}>Close</button>
            <button className="btn btn-danger" disabled={dlg.kind === "placed" && !boid.trim()} onClick={confirm}>Confirm resolution</button></div>
        </div></div></div>)}
    </div>
  );
}
