import { useEffect, useState } from "react";
import { DataTable, type Column } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";

interface Status {
  database: boolean; broker: string; target: string; demo_mode: boolean; live_trading_enabled: boolean; kill_switch: boolean;
  workers: Record<string, { at: string; message: string; age_s: number; healthy: boolean }>;
  orders: { active: number; unknown: number }; price_feed: { instruments_with_price: number; freshest_age_s: number | null };
  warnings_24h: number; active_strategies: number; alerts: string[];
}
interface Ev { id: string; component: string; level: string; message: string; at: string }
interface Au { id: string; action: string; detail: Record<string, unknown>; at: string }

export default function SystemMonitoring() {
  const [s, setS] = useState<Status | null>(null);
  const [ev, setEv] = useState<Ev[] | null>(null);
  const [au, setAu] = useState<Au[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const load = () => {
      api.get("/system/status").then((r) => { setS(r.data); setError(null); }).catch((e) => setError(errMsg(e)));
      api.get("/system/events").then((r) => setEv(r.data.items)).catch(() => setEv([]));
      api.get("/audit-logs").then((r) => setAu(r.data.items)).catch(() => setAu([]));
    };
    load(); const t = setInterval(load, 15000); return () => clearInterval(t);
  }, []);
  const ok = (b: boolean) => <span className={b ? "pnl-up" : "pnl-down"}>{b ? "OK" : "DOWN"}</span>;
  const card = (l: string, v: React.ReactNode) => <div className="col-md-3 col-6"><div className="card stat-card"><div className="label">{l}</div><div className="value">{v}</div></div></div>;
  const evCols: Column<Ev>[] = [{ key: "at", header: "Time", render: (e) => new Date(e.at).toLocaleString() }, { key: "level", header: "Level" }, { key: "component", header: "Component" }, { key: "message", header: "Message" }];
  const auCols: Column<Au>[] = [{ key: "at", header: "Time", render: (e) => new Date(e.at).toLocaleString() }, { key: "action", header: "Action" }, { key: "detail", header: "Detail", value: (a) => JSON.stringify(a.detail), render: (a) => <code className="small">{JSON.stringify(a.detail).slice(0, 120)}</code> }];
  return (
    <div>
      <PageHeader title="System Monitoring" subtitle="Health of the database, workers, orders and feeds. Refreshes every 15 seconds." />
      {error && <div className="alert alert-danger py-2" role="alert">{error}</div>}
      {s && <>
        {s.alerts.length === 0 ? <div className="alert alert-success py-2 small">No active alerts.</div>
          : <div className="alert alert-warning py-2"><b>Needs attention</b><ul className="mb-0">{s.alerts.map((a) => <li key={a}>{a}</li>)}</ul></div>}
        <div className="row g-3 mb-3">
          {card("Database", ok(s.database))}{card("Order target", s.target)}
          {card("Kill switch", <span className={s.kill_switch ? "pnl-down" : ""}>{s.kill_switch ? "ACTIVE" : "off"}</span>)}{card("Live trading flag", s.live_trading_enabled ? "enabled" : "disabled")}
          {card("Active orders", String(s.orders.active))}{card("UNKNOWN orders", <span className={s.orders.unknown ? "pnl-down" : ""}>{s.orders.unknown}</span>)}
          {card("Active strategies", String(s.active_strategies))}{card("Warnings (24h)", String(s.warnings_24h))}
        </div>
        <div className="card p-3 mb-3"><h6>Workers</h6>
          {Object.keys(s.workers).length === 0 ? <div className="small text-secondary">No worker has reported yet.</div> : Object.entries(s.workers).map(([n, w]) => (
            <div key={n} className="small">{n}: {ok(w.healthy)} · last heartbeat {w.age_s}s ago · {w.message}</div>))}
          <div className="small text-secondary mt-2">Price feed: {s.price_feed.instruments_with_price} instrument(s) with a price{s.price_feed.freshest_age_s !== null ? `, freshest ${s.price_feed.freshest_age_s}s old` : ""}.
            {s.broker !== "mock" && s.price_feed.instruments_with_price === 0 ? " No live market feed is connected for this broker yet." : ""}</div></div>
      </>}
      <div className="card p-3 mb-3"><h6>Recent system events</h6><DataTable columns={evCols} rows={ev} emptyMessage="No warnings or errors recorded." /></div>
      <div className="card p-3"><h6>Audit log</h6><DataTable columns={auCols} rows={au} emptyMessage="No audit entries." /></div>
    </div>
  );
}
