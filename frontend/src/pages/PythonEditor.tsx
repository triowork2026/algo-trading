import { PageHeader } from "../components/PageHeader";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../services/api";
import { TIMEFRAMES, errMsg } from "../types/strategy";

const TEMPLATE = `class TradingStrategy:

    def generate_signal(self, market_data):

        ema_fast = market_data.ema(9, "5m")
        ema_slow = market_data.ema(21, "5m")
        rsi = market_data.rsi(14, "5m")

        if ema_fast > ema_slow and rsi > 50:
            return "BUY"

        return "HOLD"
`;

export default function PythonEditor() {
  const nav = useNavigate();
  const [source, setSource] = useState(TEMPLATE);
  const [tfs, setTfs] = useState<string[]>(["5m"]);
  const [name, setName] = useState("");
  const [exchange, setExchange] = useState("NSE");
  const [symbol, setSymbol] = useState("");
  const [out, setOut] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  async function run<T>(fn: () => Promise<T>) { setBusy(true); try { await fn(); } catch (e) { setOut({ ok: false, text: errMsg(e) }); } finally { setBusy(false); } }

  const validate = () => run(async () => {
    const r = await api.post("/python-strategies/validate", { source, timeframes: tfs });
    setOut(r.data.valid ? { ok: true, text: "Source passes static validation." }
      : { ok: false, text: r.data.issues.map((i: { line: number; msg: string }) => `line ${i.line}: ${i.msg}`).join("\n") });
  });
  const test = () => run(async () => {
    const r = await api.post("/python-strategies/test-run", { source, timeframes: tfs });
    setOut(r.data.ok ? { ok: true, text: `Sandbox result on SYNTHETIC DEMO data: ${r.data.action}${r.data.network_isolated ? "" : " (note: network namespace isolation unavailable on this host)"}` }
      : { ok: false, text: r.data.error });
  });
  const save = () => run(async () => {
    const config = { kind: "python", name, description: "", exchange, symbol, execution_mode: "paper", entry: null, exit: null,
      python_timeframes: tfs, stop_loss_pct: null, target_pct: null, position_sizing: { mode: "fixed_qty", value: 1 } };
    await api.post("/strategies", { config, source });
    nav("/strategies");
  });

  return (
    <div>
      <PageHeader title="Python Strategy Editor" subtitle="Write sandboxed strategy logic in Python." />
      <div className="alert alert-warning py-2 small">
        Runs in a restricted sandbox (no imports, files, network or broker access; time, CPU and memory limits). Output is only BUY / SELL / HOLD and passes the same risk checks as any strategy.
        Developer-supplied algorithms may be treated as vendor algos for regulatory purposes. See Compliance docs.
      </div>
      <div className="row g-2 mb-2">
        <div className="col-md-4"><label className="form-label" htmlFor="py-name">Name</label><input id="py-name" className="form-control" value={name} onChange={(e) => setName(e.target.value)} /></div>
        <div className="col-md-2"><label className="form-label" htmlFor="py-ex">Exchange</label><select id="py-ex" className="form-select" value={exchange} onChange={(e) => setExchange(e.target.value)}><option>NSE</option><option>BSE</option></select></div>
        <div className="col-md-3"><label className="form-label" htmlFor="py-sym">Symbol</label><input id="py-sym" className="form-control" value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} /></div>
        <div className="col-md-3"><span className="form-label d-block">Timeframes used</span>
          {TIMEFRAMES.map((t) => (<label key={t} className="me-2 small"><input type="checkbox" className="form-check-input me-1" checked={tfs.includes(t)}
            onChange={(e) => setTfs(e.target.checked ? [...tfs, t] : tfs.filter((x) => x !== t))} />{t}</label>))}</div>
      </div>
      <textarea className="form-control font-monospace mb-2" style={{ minHeight: 320, whiteSpace: "pre", tabSize: 4 }} spellCheck={false}
        aria-label="Strategy source" value={source} onChange={(e) => setSource(e.target.value)} />
      {out && <pre className={`alert alert-${out.ok ? "success" : "danger"} py-2`} role="alert">{out.text}</pre>}
      <div className="d-flex gap-2">
        <button className="btn btn-outline-primary" disabled={busy} onClick={validate}>Validate</button>
        <button className="btn btn-outline-primary" disabled={busy} onClick={test}>Test run (demo data)</button>
        <button className="btn btn-primary" disabled={busy || !name || !symbol || tfs.length === 0} onClick={save}>Save strategy</button>
      </div>
      <details className="mt-3 small text-secondary"><summary>Available API</summary>
        <pre className="card p-2">{`market_data.close/open/high/low/volume(tf, shift=0)
market_data.ema/sma/rsi(period, tf, shift=0)
market_data.macd/macd_signal/macd_hist(tf, shift=0)
Return "BUY", "SELL" or "HOLD". Missing data = NaN (comparisons are False).`}</pre></details>
    </div>
  );
}
