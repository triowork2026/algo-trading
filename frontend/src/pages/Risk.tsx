import { PageHeader } from "../components/PageHeader";
import { useCallback, useEffect, useState } from "react";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { ErrorState, Loading } from "../components/StateViews";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";
import { CompliancePanel } from "../components/CompliancePanel";

interface Settings {
  max_capital: string; max_order_value: string; max_daily_loss: string; max_exposure: string;
  max_open_positions: number; max_quantity: number; stale_price_seconds: number;
  session_start: string; session_end: string; allowed_instruments: string[] | null; kill_switch: boolean; unconfigured: string[];
}

const MONEY: [keyof Settings, string][] = [["max_capital", "Maximum capital (₹)"], ["max_order_value", "Maximum order value (₹)"],
  ["max_daily_loss", "Maximum daily loss (₹)"], ["max_exposure", "Maximum exposure (₹)"]];
const INTS: [keyof Settings, string][] = [["max_open_positions", "Maximum open positions"], ["max_quantity", "Maximum quantity per order"],
  ["stale_price_seconds", "Stale-price limit (seconds)"]];

export default function Risk() {
  const [s, setS] = useState<Settings | null>(null);
  const [form, setForm] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [dlg, setDlg] = useState<null | "on" | "off">(null);

  const load = useCallback(() => {
    api.get<Settings>("/risk/settings").then((r) => {
      setS(r.data);
      setForm({ ...Object.fromEntries([...MONEY, ...INTS].map(([k]) => [k, String(r.data[k])])),
        session_start: r.data.session_start, session_end: r.data.session_end, allowed: (r.data.allowed_instruments ?? []).join(", ") });
    }).catch((e) => setError(errMsg(e)));
  }, []);
  useEffect(load, [load]);

  async function save() {
    setMsg(null); setError(null);
    const allowed = form.allowed.split(",").map((x) => x.trim().toUpperCase()).filter(Boolean);
    const body: Record<string, unknown> = { session_start: form.session_start, session_end: form.session_end, allowed_instruments: allowed.length ? allowed : null };
    for (const [k] of MONEY) body[k] = form[k];
    for (const [k] of INTS) body[k] = Number(form[k]);
    try { await api.put("/risk/settings", body); setMsg("Risk settings saved."); load(); } catch (e) { setError(errMsg(e)); }
  }
  async function kill(enabled: boolean) {
    setDlg(null);
    try { const r = await api.post("/risk/kill-switch", { enabled, confirm: true }); setMsg(enabled ? `Kill switch ON. ${r.data.strategies_paused} live strategy(ies) paused.` : "Kill switch OFF. Paused strategies stay paused until you resume them."); load(); }
    catch (e) { setError(errMsg(e)); }
  }

  if (!s) return error ? <ErrorState message={error} /> : <Loading />;
  const f = (k: string) => ({ value: form[k] ?? "", onChange: (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value }) });
  return (
    <div>
      <PageHeader title="Risk Management" subtitle="Backend-enforced limits and the emergency kill switch." />
      {error && <div className="alert alert-danger py-2" role="alert">{error}</div>}
      {msg && <div className="alert alert-success py-2">{msg}</div>}
      {s.unconfigured.length > 0 && <div className="alert alert-warning py-2">Limits not configured: {s.unconfigured.join(", ")}. New entries are blocked until every limit is set (fail-closed).</div>}
      <div className={`card p-3 mb-3 border-${s.kill_switch ? "danger" : "secondary"}`}>
        <div className="d-flex justify-content-between align-items-center">
          <div><h6 className="m-0">Emergency kill switch: <span className={s.kill_switch ? "pnl-down" : "pnl-up"}>{s.kill_switch ? "ACTIVE" : "off"}</span></h6>
            <div className="small text-secondary">Blocks all new entries and pauses manual/auto strategies. Existing positions and protective exit orders are not cancelled; manage them deliberately.</div></div>
          {s.kill_switch ? <button className="btn btn-outline-success" onClick={() => setDlg("off")}>Disable…</button>
            : <button className="btn btn-danger" onClick={() => setDlg("on")}>Activate kill switch</button>}
        </div>
      </div>
      <div className="card p-3 mb-3">
        <h6>Limits (enforced by the backend)</h6>
        <div className="row g-2">
          {MONEY.map(([k, l]) => <div className="col-md-3" key={k}><label className="form-label" htmlFor={k}>{l}</label><input id={k} type="number" min={0} className="form-control" {...f(k)} /></div>)}
          {INTS.map(([k, l]) => <div className="col-md-3" key={k}><label className="form-label" htmlFor={k}>{l}</label><input id={k} type="number" min={0} className="form-control" {...f(k)} /></div>)}
          <div className="col-md-3"><label className="form-label" htmlFor="ss">Session start (IST)</label><input id="ss" className="form-control" placeholder="09:20" {...f("session_start")} /></div>
          <div className="col-md-3"><label className="form-label" htmlFor="se">Session end (IST)</label><input id="se" className="form-control" placeholder="15:15" {...f("session_end")} /></div>
          <div className="col-12"><label className="form-label" htmlFor="al">Allowed instruments (comma separated, e.g. NSE:RELIANCE; empty = no restriction)</label><input id="al" className="form-control" {...f("allowed")} /></div>
        </div>
        <div className="mt-3"><button className="btn btn-primary" onClick={save}>Save limits</button></div>
      </div>
      <CompliancePanel />
      <ConfirmDialog open={dlg === "on"} title="Activate kill switch" body="New entries will be blocked immediately and manual/auto strategies paused. Open positions are not touched." confirmLabel="Activate" onCancel={() => setDlg(null)} onConfirm={() => kill(true)} />
      <ConfirmDialog open={dlg === "off"} title="Disable kill switch" body="New entries become possible again, subject to risk limits. Paused strategies will not resume automatically." confirmLabel="Disable" onCancel={() => setDlg(null)} onConfirm={() => kill(false)} />
    </div>
  );
}
