import { useEffect, useState } from "react";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";
import type { ComplianceInfo } from "../types/trading";

const ALGO = ["not_required", "registered", "pending", "unknown"];

/** Records the client's own attestations. It never grants permission: confirm each item with the broker. */
export function CompliancePanel() {
  const [c, setC] = useState<ComplianceInfo | null>(null);
  const [ip, setIp] = useState("");
  const [ref, setRef] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = () => api.get("/compliance").then((r) => { if (r.data?.gate) setC(r.data); }).catch(() => undefined);
  useEffect(() => { load(); }, []);
  async function put(body: Record<string, unknown>) {
    setError(null); setMsg(null);
    try { const r = await api.put("/compliance", body); setC(r.data); setMsg("Saved."); } catch (e) { setError(errMsg(e)); }
  }
  if (!c) return null;
  const v = c.values as Record<string, unknown>;
  return (
    <div className="card p-3 mb-3">
      <h6>Broker and compliance checklist</h6>
      <div className="small text-secondary mb-2">{c.note}</div>
      {error && <div className="alert alert-danger py-2">{error}</div>}{msg && <div className="alert alert-success py-2">{msg}</div>}
      <div className="small mb-2">Order target: <code>{c.target}</code> · Live trading flag: <b>{c.live_trading_enabled ? "enabled" : "disabled"}</b></div>
      {(["manual", "auto"] as const).map((m) => (
        <div key={m} className="small">{m === "manual" ? "Manual live orders" : "Automatic orders"}: {c.gate[m].allowed ? <b className="pnl-up">allowed</b> : <><b className="pnl-down">blocked</b>: {c.gate[m].missing.join("; ")}</>}</div>))}
      <hr />
      <div className="row g-2 align-items-end">
        <div className="col-md-4"><label className="form-label" htmlFor="sip">Registered static IP</label><input id="sip" className="form-control" value={ip} placeholder={String(v.static_ip ?? "")} onChange={(e) => setIp(e.target.value)} /></div>
        <div className="col-md-4"><label className="form-label" htmlFor="cref">Broker written confirmation reference (auto only)</label><input id="cref" className="form-control" value={ref} placeholder={String(v.confirmation_reference ?? "")} onChange={(e) => setRef(e.target.value)} /></div>
        <div className="col-md-4"><label className="form-label" htmlFor="alg">Algo registration status (auto only)</label>
          <select id="alg" className="form-select" value={String(v.algo_registration_status ?? "")} onChange={(e) => e.target.value && put({ algo_registration_status: e.target.value })}>
            <option value="">not set</option>{ALGO.map((a) => <option key={a}>{a}</option>)}</select></div>
        <div className="col-12 d-flex gap-2 flex-wrap">
          <button className="btn btn-outline-primary" onClick={() => put({ static_ip_registered: true, static_ip: ip || v.static_ip, operator_acknowledged: true })}>Record static IP + acknowledge</button>
          <button className="btn btn-outline-primary" disabled={!ref} onClick={() => put({ broker_written_confirmation: true, confirmation_reference: ref })}>Record broker confirmation</button>
        </div>
      </div>
    </div>
  );
}
