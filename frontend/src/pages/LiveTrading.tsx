import { useCallback, useEffect, useRef, useState } from "react";
import { PageHeader } from "../components/PageHeader";
import { TargetBadge } from "../components/TargetBadge";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";
import { newKey, type ComplianceInfo, type Order, type Preview, type Signal } from "../types/trading";

function PreviewBox({ p }: { p: Preview }) {
  return (
    <div className="small border rounded p-2 mt-2" aria-label="Order preview">
      <div>Reference price: <b>{p.price_known ? p.reference_price : "unknown"}</b>{p.price_age_s !== null && ` (${p.price_age_s.toFixed(0)}s old)`}</div>
      {p.quantity !== undefined && <div>Quantity: <b>{p.quantity}</b></div>}
      {!p.gate.allowed && <div className="text-danger">Compliance gate: {p.gate.missing.join("; ")}</div>}
      {p.risk.violations.map((v) => <div key={v.code} className="text-danger">{v.code}: {v.msg}</div>)}
      {p.stop_price && p.target_price && <div>Protective orders: stop-loss <b>{Number(p.stop_price)}</b> / target <b>{Number(p.target_price)}</b> {p.trail_jump && <> with a trailing step of <b>{Number(p.trail_jump)}</b></>} (cancel each other when one fills)</div>}
      {(p.protection_problems ?? []).map((x) => <div key={x} className="text-danger">Protection: {x}</div>)}
      {p.expired && <div className="text-danger">Signal expired.</div>}
      <div className={p.can_submit ? "pnl-up" : "pnl-down"}>{p.can_submit ? "Passes compliance gate and risk checks." : "Would be blocked."}</div>
    </div>
  );
}

export default function LiveTrading() {
  const [comp, setComp] = useState<ComplianceInfo | null>(null);
  const [signals, setSignals] = useState<Signal[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [prev, setPrev] = useState<Record<string, Preview>>({});
  const [busy, setBusy] = useState(false);
  const [f, setF] = useState({ exchange: "NSE", symbol: "", side: "BUY", quantity: "1", order_type: "MARKET", price: "", stop: "", target: "", trail: "" });
  const [fp, setFp] = useState<Preview | null>(null);
  const [confirming, setConfirming] = useState(false);
  const key = useRef(newKey()); // one key per order attempt: a double click or retry can never place twice

  const load = useCallback(() => {
    api.get("/compliance").then((r) => setComp(r.data)).catch((e) => setError(errMsg(e)));
    api.get("/signals", { params: { status: "new", page_size: 50 } }).then((r) => setSignals(r.data.items)).catch((e) => setError(errMsg(e)));
  }, []);
  useEffect(() => { load(); const t = setInterval(load, 10000); return () => clearInterval(t); }, [load]);

  async function run(fn: () => Promise<string>) {
    setBusy(true); setError(null); setMsg(null);
    try { setMsg(await fn()); } catch (e) { setError(errMsg(e)); } finally { setBusy(false); load(); }
  }
  const body = (confirm: boolean) => ({ exchange: f.exchange, symbol: f.symbol.trim().toUpperCase(), side: f.side, quantity: Number(f.quantity),
    order_type: f.order_type, price: f.order_type === "LIMIT" ? f.price : undefined,
    stop_price: f.side === "BUY" && f.stop && f.target ? f.stop : undefined, target_price: f.side === "BUY" && f.stop && f.target ? f.target : undefined,
    trail_jump: f.side === "BUY" && f.stop && f.target && f.trail ? f.trail : undefined, client_key: key.current, confirm });
  const half = f.side === "BUY" && !!f.stop !== !!f.target;   // only one of stop/target: never silently drop it
  const orderMsg = (o: Order) => `Order ${o.status}${o.needs_attention ? ": outcome unknown, see Orders. It was NOT re-sent." : "."}`;

  return (
    <div>
      <PageHeader title="Live Trading" subtitle="Manual orders and approval of strategy signals. Nothing is sent without your explicit confirmation." />
      <TargetBadge target={comp?.target} />
      {comp && !comp.gate.manual.allowed && <div className="alert alert-warning py-2 small">Manual live orders are blocked: {comp.gate.manual.missing.join("; ")}. Set these on the Risk Management page.</div>}
      {error && <div className="alert alert-danger py-2" role="alert">{error}</div>}
      {msg && <div className="alert alert-success py-2">{msg}</div>}

      <div className="card p-3 mb-3">
        <h6>Signals awaiting your approval</h6>
        {signals === null ? <div className="small text-secondary">Loading…</div> : signals.length === 0 ? <div className="small text-secondary">No pending signals. Manual-mode strategies produce signals here.</div> : (
          <div className="d-flex flex-column gap-2">{signals.map((s) => (
            <div key={s.id} className="border rounded p-2">
              <div className="d-flex justify-content-between flex-wrap gap-2">
                <div><b>{s.side} {s.symbol}</b> from <i>{s.strategy}</i> v{s.version}{s.expired && <span className="badge text-bg-secondary ms-2">expired</span>}</div>
                <div className="d-flex gap-2">
                  <button className="btn btn-sm btn-outline-secondary" disabled={busy} onClick={() => run(async () => { const r = await api.post(`/signals/${s.id}/preview`); setPrev((p) => ({ ...p, [s.id]: r.data })); return "Preview ready."; })}>Preview</button>
                  <button className="btn btn-sm btn-success" disabled={busy || s.expired || !prev[s.id]?.can_submit}
                    title={prev[s.id] ? "" : "Preview first"} onClick={() => { if (window.confirm(`Approve ${s.side} ${s.symbol}? This sends a real order to the ${comp?.target ?? "broker"} target.`)) run(async () => orderMsg((await api.post(`/signals/${s.id}/approve`, { confirm: true })).data)); }}>Approve</button>
                  <button className="btn btn-sm btn-outline-danger" disabled={busy} onClick={() => run(async () => { await api.post(`/signals/${s.id}/reject`); return "Signal rejected."; })}>Reject</button>
                </div>
              </div>
              <ul className="small mb-0 mt-1">{(Array.isArray(s.reasons) ? s.reasons : [JSON.stringify(s.reasons)]).map((r, i) => <li key={i}>{r}</li>)}</ul>
              <div className="small text-secondary">Candles: {Object.entries(s.candle_refs ?? {}).map(([k, v]) => `${k} ${v}`).join(", ") || "n/a"}</div>
              {prev[s.id] && <PreviewBox p={prev[s.id]} />}
            </div>))}</div>)}
      </div>

      <div className="card p-3">
        <h6>Manual order</h6>
        <div className="row g-2">
          <div className="col-md-2"><label className="form-label" htmlFor="ex">Exchange</label><select id="ex" className="form-select" value={f.exchange} onChange={(e) => setF({ ...f, exchange: e.target.value })}><option>NSE</option><option>BSE</option></select></div>
          <div className="col-md-3"><label className="form-label" htmlFor="sy">Symbol</label><input id="sy" className="form-control" placeholder="RELIANCE" value={f.symbol} onChange={(e) => { setF({ ...f, symbol: e.target.value }); setFp(null); }} /></div>
          <div className="col-md-2"><label className="form-label" htmlFor="sd">Side</label><select id="sd" className="form-select" value={f.side} onChange={(e) => { setF({ ...f, side: e.target.value }); setFp(null); }}><option>BUY</option><option>SELL</option></select></div>
          <div className="col-md-2"><label className="form-label" htmlFor="qt">Quantity</label><input id="qt" type="number" min={1} className="form-control" value={f.quantity} onChange={(e) => { setF({ ...f, quantity: e.target.value }); setFp(null); }} /></div>
          <div className="col-md-2"><label className="form-label" htmlFor="ot">Type</label><select id="ot" className="form-select" value={f.order_type} onChange={(e) => { setF({ ...f, order_type: e.target.value }); setFp(null); }}><option>MARKET</option><option>LIMIT</option></select></div>
          {f.order_type === "LIMIT" && <div className="col-md-2"><label className="form-label" htmlFor="pr">Limit price</label><input id="pr" type="number" min={0} step="0.05" className="form-control" value={f.price} onChange={(e) => { setF({ ...f, price: e.target.value }); setFp(null); }} /></div>}
          {f.side === "BUY" && <>
            <div className="col-md-2"><label className="form-label" htmlFor="sl">Stop-loss price</label><input id="sl" type="number" min={0} step="0.05" className="form-control" placeholder="optional" value={f.stop} onChange={(e) => { setF({ ...f, stop: e.target.value }); setFp(null); }} /></div>
            <div className="col-md-2"><label className="form-label" htmlFor="tg">Target price</label><input id="tg" type="number" min={0} step="0.05" className="form-control" placeholder="optional" value={f.target} onChange={(e) => { setF({ ...f, target: e.target.value }); setFp(null); }} /></div>
            <div className="col-md-2"><label className="form-label" htmlFor="tr">Trailing step (₹)</label><input id="tr" type="number" min={0} step="0.05" className="form-control" placeholder="optional" disabled={!f.stop || !f.target}
              aria-describedby="tr-help" value={f.trail} onChange={(e) => { setF({ ...f, trail: e.target.value }); setFp(null); }} /></div></>}
        </div>
        {half && <div className="alert alert-warning py-2 small mt-2" role="alert">Enter both a stop-loss and a target, or clear both. An order with only one is not sent.</div>}
        {f.side === "BUY" && f.stop && f.target && <div id="tr-help" className="small text-secondary mt-2">Trailing step: the broker raises the stop by this many rupees each time the price rises that much above the entry (the stop never falls). Leave empty for a fixed stop.</div>}
        {f.side === "BUY" && (f.stop || f.target) && <div className="small text-secondary mt-2">Stop-loss and target are placed at the broker together with the entry (one cancels the other). Both are required; the entry becomes a limit order slightly above the last price.</div>}
        <div className="mt-3 d-flex gap-2">
          <button className="btn btn-outline-primary" disabled={busy || !f.symbol || half} onClick={() => run(async () => { setFp((await api.post("/orders/preview", body(false))).data); return "Preview ready."; })}>Preview</button>
          <button className="btn btn-danger" disabled={busy || half || !fp?.can_submit} title={fp ? "" : "Preview first"} onClick={() => setConfirming(true)}>Place order…</button>
        </div>
        {fp && <PreviewBox p={fp} />}
      </div>

      {confirming && (
        <div className="modal d-block modal-backdrop-soft" role="dialog" aria-modal="true" onKeyDown={(e) => e.key === "Escape" && setConfirming(false)}>
          <div className="modal-dialog modal-dialog-centered"><div className="modal-content fade-in">
            <div className="modal-header"><h5 className="modal-title">Confirm order</h5></div>
            <div className="modal-body">
              <p className="mb-1"><b>{f.side} {f.quantity} {f.exchange}:{f.symbol.toUpperCase()}</b> {f.order_type === "LIMIT" ? `limit ${f.price}` : "at market"}
                {f.side === "BUY" && f.stop && f.target ? ` with stop-loss ${f.stop} and target ${f.target}${f.trail ? `, trailing by ${f.trail}` : ""}` : ""}</p>
              <p className="small mb-0">Target: <code>{comp?.target}</code>{comp?.target === "production" ? ". This uses real money." : ". No real money moves."}</p>
            </div>
            <div className="modal-footer">
              <button className="btn btn-outline-secondary" onClick={() => setConfirming(false)}>Cancel</button>
              <button className="btn btn-danger" autoFocus disabled={busy} onClick={() => { setConfirming(false); run(async () => { const o = (await api.post("/orders", body(true))).data as Order; key.current = newKey(); setFp(null); return orderMsg(o); }); }}>Send order</button>
            </div>
          </div></div>
        </div>)}
    </div>
  );
}
