import { useCallback, useEffect, useState } from "react";
import { PageHeader } from "../components/PageHeader";
import { TargetBadge } from "../components/TargetBadge";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";

interface Conn {
  broker: string; simulated: boolean; target: string; environment: string | null; live_trading_enabled: boolean;
  credentials: Record<string, boolean>; capabilities: { protective_orders: boolean; live_feed: boolean };
  tokens: { order: TokenInfo; feed: TokenInfo; renewal: string | null; renewal_enabled: boolean } | null;
  market_feed: { message: string; at: string } | null; instruments: number; note: string;
}
interface TokenInfo { state: "valid" | "expiring" | "expired" | "unknown" | "missing"; expires_at: string | null; remaining_s: number | null; source: string | null; renewed_at: string | null }
interface TestResult { ok: boolean; error?: string; checked_at: string; account?: { client_id: string; name: string; available: string; total: string } }

const hours = (t: TokenInfo) => (t.remaining_s == null ? "expiry unknown" : t.remaining_s <= 0 ? "expired" : `${Math.floor(t.remaining_s / 3600)} h ${Math.floor((t.remaining_s % 3600) / 60)} min left`);
const tokenCell = (t: TokenInfo) => t.state === "missing" ? <span className="text-secondary">not set</span>
  : <span className={t.state === "valid" ? "pnl-up" : t.state === "unknown" ? "text-secondary" : "pnl-down"}>{t.state} · {hours(t)}{t.source === "renewed" ? " · renewed" : ""}</span>;
const yn = (b: boolean) => <span className={b ? "pnl-up" : "text-secondary"}>{b ? "configured" : "not set"}</span>;

export default function BrokerConnection() {
  const [c, setC] = useState<Conn | null>(null);
  const [test, setTest] = useState<TestResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => { api.get("/broker/connection").then((r) => setC(r.data)).catch((e) => setError(errMsg(e))); }, []);
  useEffect(load, [load]);

  async function run(fn: () => Promise<void>) {
    setBusy(true); setError(null); setMsg(null);
    try { await fn(); } catch (e) { setError(errMsg(e)); } finally { setBusy(false); load(); }
  }
  const row = (k: string, v: React.ReactNode) => <tr key={k}><th scope="row" className="w-50 fw-normal text-secondary">{k}</th><td>{v}</td></tr>;
  return (
    <div>
      <PageHeader title="Broker Connection" subtitle="Which broker the app talks to, whether it is reachable, and what is configured. Credentials are never shown." />
      {c && <TargetBadge target={c.target} />}
      {error && <div className="alert alert-danger py-2" role="alert">{error}</div>}
      {msg && <div className="alert alert-success py-2">{msg}</div>}
      {c?.simulated && <div className="alert alert-warning py-2 small">{c.note}</div>}
      {c && <div className="row g-3">
        <div className="col-lg-6"><div className="card p-3 h-100"><h6>Configuration</h6>
          <table className="table table-sm mb-0"><tbody>
            {row("Broker", <b>{c.broker}</b>)}{row("Environment", c.environment ?? (c.simulated ? "simulator" : "n/a"))}
            {row("Order target", <code>{c.target}</code>)}{row("Live trading flag", c.live_trading_enabled ? "enabled" : "disabled")}
            {row("Order client id", yn(c.credentials.order_client_id))}{row("Order access token", yn(c.credentials.order_token))}
            {row("Feed client id", yn(c.credentials.feed_client_id))}{row("Feed access token", yn(c.credentials.feed_token))}
            {row("Protective stop/target orders", c.capabilities.protective_orders ? "supported" : "not available in this environment")}
            {row("Instruments loaded", c.instruments)}
          </tbody></table>
          {!c.simulated && <div className="small text-secondary mt-2">{c.note}</div>}
        </div></div>
        <div className="col-lg-6"><div className="card p-3 h-100"><h6>Connection test</h6>
          <p className="small text-secondary">Read-only: signs in, verifies the account id and reads funds. Nothing is placed or changed.</p>
          <div><button className="btn btn-primary" disabled={busy} onClick={() => run(async () => setTest((await api.post("/broker/test")).data))}>Test connection</button></div>
          {test && (test.ok && test.account ? (
            <div className="mt-3 small"><div className="pnl-up fw-semibold">Connected</div>
              <div>Account: {test.account.client_id}{test.account.name ? ` (${test.account.name})` : ""}</div>
              <div>Available funds: ₹{Number(test.account.available).toLocaleString("en-IN")}{c.simulated ? " (simulated)" : ""}</div>
              <div className="text-secondary">Checked {new Date(test.checked_at).toLocaleTimeString()}</div></div>
          ) : <div className="alert alert-danger py-2 small mt-3" role="alert">Not connected: {test.error ?? "unknown error"}</div>)}
          <hr />
          {c.tokens && <><h6>Access token</h6>
            <p className="small text-secondary mb-2">Dhan tokens last 24 hours. Production tokens are renewed automatically before they expire; an expired token cannot be renewed
              (generate a new one at web.dhan.co and run <code>set_token</code> on the server, see the runbook). The token itself is never shown.</p>
            <table className="table table-sm mb-2"><tbody>{row("Order token", tokenCell(c.tokens.order))}{row("Feed token", tokenCell(c.tokens.feed))}
              {c.tokens.renewal_enabled && row("Auto-renewal", <span className="small">{c.tokens.renewal ?? "not reported yet"}</span>)}</tbody></table>
            {c.tokens.renewal_enabled && <div><button className="btn btn-outline-primary" disabled={busy || c.tokens.order.state === "expired" || c.tokens.order.state === "missing"}
              onClick={() => run(async () => { const r = (await api.post("/broker/token/renew")).data; if (r.ok) setMsg("Order token renewed for another 24 hours."); else setError(r.error ?? "Renewal failed."); })}>Renew order token now</button></div>}
            <hr /></>}
          <h6>Instruments</h6>
          <p className="small text-secondary mb-2">Loads the tradable instrument list from the broker so orders and strategies can find symbols.</p>
          <div><button className="btn btn-outline-primary" disabled={busy} onClick={() => run(async () => { const r = await api.post("/instruments/sync"); setMsg(`Instruments synced: ${r.data.added} added, ${r.data.total} total.`); })}>Sync instruments</button></div>
          <hr />
          <h6>Market feed</h6>
          <div className="small">{c.market_feed ? <>Worker: {c.market_feed.message} <span className="text-secondary">({new Date(c.market_feed.at).toLocaleTimeString()})</span></>
            : c.simulated ? "The simulator provides demo prices; no external feed is used." : "The market worker has not reported yet."}</div>
        </div></div>
      </div>}
    </div>
  );
}
