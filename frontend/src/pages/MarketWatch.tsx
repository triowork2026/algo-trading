import { useCallback, useEffect, useState } from "react";
import { Empty } from "../components/StateViews";
import { PageHeader } from "../components/PageHeader";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";
import { pnlCls } from "../types/trading";

interface Row {
  exchange: string; symbol: string; name: string | null; price: string | null; age_s: number | null; stale: boolean;
  day_open: string | null; day_high: string | null; day_low: string | null; change: string | null; change_pct: number | null;
}
interface Data { items: Row[]; stale_after_s: number; simulated: boolean; note: string }
interface Ins { exchange: string; symbol: string; name: string | null }

const n = (v: string | null) => (v === null ? "—" : Number(v).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));

export default function MarketWatch() {
  const [d, setD] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [exchange, setExchange] = useState("NSE");
  const [symbol, setSymbol] = useState("");
  const [hints, setHints] = useState<Ins[]>([]);
  const load = useCallback(() => { api.get("/market/watchlist").then((r) => { setD(r.data); setError(null); }).catch((e) => setError(errMsg(e))); }, []);
  useEffect(() => { load(); const t = setInterval(load, 3000); return () => clearInterval(t); }, [load]);
  useEffect(() => {
    if (symbol.length < 1) { setHints([]); return; }
    const t = setTimeout(() => api.get("/instruments", { params: { q: symbol, limit: 8 } }).then((r) => setHints(r.data)).catch(() => setHints([])), 200);
    return () => clearTimeout(t);
  }, [symbol]);

  async function add() {
    const s = symbol.trim().toUpperCase(); if (!s) return;
    try { await api.post("/market/watchlist", { exchange, symbol: s }); setSymbol(""); setHints([]); setError(null); load(); } catch (e) { setError(errMsg(e)); }
  }
  async function remove(r: Row) {
    try { await api.delete(`/market/watchlist/${r.exchange}/${r.symbol}`); load(); } catch (e) { setError(errMsg(e)); }
  }
  return (
    <div>
      <PageHeader title="Market Watch" subtitle="Your watchlist with the latest price, how fresh it is, and today's range." />
      {d?.simulated && <div className="alert alert-warning py-2 small">Demo mode: {d.note}</div>}
      {error && <div className="alert alert-danger py-2" role="alert">{error}</div>}
      <div className="card p-3 mb-3">
        <form className="row g-2 align-items-end" onSubmit={(e) => { e.preventDefault(); add(); }}>
          <div className="col-auto"><label className="form-label" htmlFor="mw-ex">Exchange</label>
            <select id="mw-ex" className="form-select" value={exchange} onChange={(e) => setExchange(e.target.value)}><option>NSE</option><option>BSE</option></select></div>
          <div className="col-md-4"><label className="form-label" htmlFor="mw-sym">Symbol</label>
            <input id="mw-sym" className="form-control" list="mw-hints" placeholder="e.g. RELIANCE" autoComplete="off" value={symbol} onChange={(e) => setSymbol(e.target.value)} />
            <datalist id="mw-hints">{hints.filter((h) => h.exchange === exchange).map((h) => <option key={h.symbol} value={h.symbol}>{h.name ?? ""}</option>)}</datalist></div>
          <div className="col-auto"><button className="btn btn-primary" type="submit" disabled={!symbol.trim()}>Add to watchlist</button></div>
        </form>
      </div>
      <div className="card p-3">
        {d && d.items.length === 0 ? (
          <Empty title="Your watchlist is empty" message="Add a symbol above. If nothing matches, sync instruments on the Broker Connection page first." />
        ) : (
          <div className="table-wrap"><table className="table table-hover align-middle mb-0">
            <thead><tr><th>Instrument</th><th className="text-end">Last price</th><th className="text-end">Change</th><th className="text-end">Open</th><th className="text-end">High</th><th className="text-end">Low</th><th>Freshness</th><th /></tr></thead>
            <tbody>{(d?.items ?? []).map((r) => (
              <tr key={`${r.exchange}:${r.symbol}`}>
                <td><b>{r.exchange}:{r.symbol}</b>{r.name && <div className="small text-secondary">{r.name}</div>}</td>
                <td className={`text-end fw-semibold ${r.stale ? "text-secondary" : ""}`}>{n(r.price)}</td>
                <td className={`text-end ${pnlCls(r.change)}`}>{r.change === null ? "—" : `${Number(r.change) >= 0 ? "+" : ""}${n(r.change)} (${r.change_pct}%)`}</td>
                <td className="text-end">{n(r.day_open)}</td><td className="text-end">{n(r.day_high)}</td><td className="text-end">{n(r.day_low)}</td>
                <td>{r.price === null ? <span className="badge text-bg-secondary">no price</span>
                  : r.stale ? <span className="badge text-bg-warning" title={`older than ${d?.stale_after_s}s: orders are blocked on stale prices`}>stale · {Math.round(r.age_s ?? 0)}s</span>
                  : <span className="badge text-bg-success">live · {Math.round(r.age_s ?? 0)}s</span>}</td>
                <td className="text-end"><button className="btn btn-sm btn-outline-secondary" aria-label={`Remove ${r.symbol}`} onClick={() => remove(r)}>Remove</button></td>
              </tr>))}</tbody>
          </table></div>)}
        {d && !d.simulated && <div className="small text-secondary mt-2">{d.note}</div>}
      </div>
    </div>
  );
}
