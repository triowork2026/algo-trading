import { PageHeader } from "../components/PageHeader";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ConditionGroupEditor } from "../components/ConditionEditor";
import { api } from "../services/api";
import { emptyConfig, errMsg, type StrategyConfig } from "../types/strategy";

interface Template { key: string; label: string; params: Record<string, number | string> }

export default function StrategyBuilder() {
  const nav = useNavigate();
  const [cfg, setCfg] = useState<StrategyConfig>(emptyConfig());
  const [templates, setTemplates] = useState<Template[]>([]);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (p: Partial<StrategyConfig>) => setCfg((c) => ({ ...c, ...p }));

  useEffect(() => { api.get<Template[]>("/strategy-builder/predefined").then((r) => setTemplates(r.data)).catch(() => undefined); }, []);

  async function loadTemplate(key: string) {
    if (!key) return;
    try {
      const r = await api.post("/strategy-builder/predefined", { key, exchange: cfg.exchange, symbol: cfg.symbol || "SYMBOL", position_sizing: cfg.position_sizing });
      setCfg({ ...r.data, kind: "visual", predefined: null, name: cfg.name || r.data.name, symbol: cfg.symbol });
      setMsg({ ok: true, text: "Template loaded. Edit freely; it is saved as a visual strategy." });
    } catch (e) { setMsg({ ok: false, text: errMsg(e) }); }
  }

  async function validate() {
    setBusy(true);
    try {
      const r = await api.post("/strategy-builder/validate", { config: cfg });
      setMsg(r.data.valid ? { ok: true, text: `Valid. Timeframes used: ${r.data.timeframes.join(", ")}` }
        : { ok: false, text: r.data.errors.map((x: { loc: string; msg: string }) => `${x.loc}: ${x.msg}`).join("; ") });
    } catch (e) { setMsg({ ok: false, text: errMsg(e) }); } finally { setBusy(false); }
  }

  async function save() {
    setBusy(true);
    try { await api.post("/strategies", { config: cfg }); nav("/strategies"); }
    catch (e) { setMsg({ ok: false, text: errMsg(e) }); } finally { setBusy(false); }
  }

  const num = (v: string) => (v === "" ? null : Number(v));
  return (
    <div>
      <PageHeader title="Strategy Builder" />
      <p className="text-secondary small">Builds a normalized, validated JSON rule set. No code is generated or executed from the browser. Long-only cash equity: entry = BUY, exit = SELL of an existing position.</p>
      {msg && <div className={`alert alert-${msg.ok ? "success" : "danger"} py-2`} role="alert">{msg.text}</div>}
      <div className="card p-3 mb-3">
        <div className="row g-2">
          <div className="col-md-4"><label className="form-label" htmlFor="sb-name">Name</label>
            <input id="sb-name" className="form-control" value={cfg.name} onChange={(e) => set({ name: e.target.value })} /></div>
          <div className="col-md-2"><label className="form-label" htmlFor="sb-ex">Exchange</label>
            <select id="sb-ex" className="form-select" value={cfg.exchange} onChange={(e) => set({ exchange: e.target.value as "NSE" | "BSE" })}><option>NSE</option><option>BSE</option></select></div>
          <div className="col-md-3"><label className="form-label" htmlFor="sb-sym">Instrument symbol</label>
            <input id="sb-sym" className="form-control" value={cfg.symbol} onChange={(e) => set({ symbol: e.target.value.toUpperCase() })} /></div>
          <div className="col-md-3"><label className="form-label" htmlFor="sb-tpl">Start from template</label>
            <select id="sb-tpl" className="form-select" defaultValue="" onChange={(e) => loadTemplate(e.target.value)}>
              <option value="">— none —</option>{templates.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}</select></div>
          <div className="col-12"><label className="form-label" htmlFor="sb-desc">Description</label>
            <input id="sb-desc" className="form-control" value={cfg.description} onChange={(e) => set({ description: e.target.value })} /></div>
        </div>
      </div>

      <ConditionGroupEditor title="Entry" group={cfg.entry} onChange={(entry) => set({ entry })} />
      <ConditionGroupEditor title="Exit" group={cfg.exit} onChange={(exit) => set({ exit })} optional />

      <div className="card p-3 mb-3">
        <h6>Risk &amp; sizing</h6>
        <div className="row g-2">
          <div className="col-md-3"><label className="form-label" htmlFor="sb-sl">Stop-loss %</label>
            <input id="sb-sl" type="number" step="0.1" className="form-control" value={cfg.stop_loss_pct ?? ""} onChange={(e) => set({ stop_loss_pct: num(e.target.value) })} /></div>
          <div className="col-md-3"><label className="form-label" htmlFor="sb-tg">Target %</label>
            <input id="sb-tg" type="number" step="0.1" className="form-control" value={cfg.target_pct ?? ""} onChange={(e) => set({ target_pct: num(e.target.value) })} /></div>
          <div className="col-md-3"><label className="form-label" htmlFor="sb-tr">Trailing step %</label>
            <input id="sb-tr" type="number" step="0.1" className="form-control" value={cfg.trailing_stop_pct ?? ""} disabled={!cfg.stop_loss_pct}
              aria-describedby="sb-tr-help" onChange={(e) => set({ trailing_stop_pct: num(e.target.value) })} />
            <div id="sb-tr-help" className="form-text">Raises the stop by this % of the entry price each time the price makes that much of a new high. Needs a stop-loss.</div></div>
          <div className="col-md-3"><label className="form-label" htmlFor="sb-sz">Position sizing</label>
            <select id="sb-sz" className="form-select" value={cfg.position_sizing.mode}
              onChange={(e) => set({ position_sizing: { ...cfg.position_sizing, mode: e.target.value as "fixed_qty" | "capital_pct" } })}>
              <option value="fixed_qty">Fixed quantity</option><option value="capital_pct">% of capital</option></select></div>
          <div className="col-md-3"><label className="form-label" htmlFor="sb-szv">{cfg.position_sizing.mode === "fixed_qty" ? "Quantity" : "Percent"}</label>
            <input id="sb-szv" type="number" className="form-control" value={cfg.position_sizing.value} onChange={(e) => set({ position_sizing: { ...cfg.position_sizing, value: Number(e.target.value) } })} /></div>
          <div className="col-md-3"><label className="form-label" htmlFor="sb-mode">Execution mode</label>
            <select id="sb-mode" className="form-select" value={cfg.execution_mode} onChange={(e) => set({ execution_mode: e.target.value as "paper" | "manual" })}>
              <option value="paper">Paper</option><option value="manual">Manual approval</option></select>
            <div className="form-text">Automatic mode is locked until the compliance gate is satisfied.</div></div>
        </div>
      </div>

      <div className="d-flex gap-2 mb-3">
        <button className="btn btn-outline-primary" onClick={validate} disabled={busy}>Validate</button>
        <button className="btn btn-primary" onClick={save} disabled={busy}>Save strategy</button>
        <button className="btn btn-outline-secondary" disabled title="Backtesting arrives in Phase 4">Backtest</button>
      </div>
      <details><summary className="small text-secondary">Normalized JSON</summary><pre className="small card p-2">{JSON.stringify(cfg, null, 2)}</pre></details>
    </div>
  );
}
