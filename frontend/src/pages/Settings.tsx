import { useEffect, useState } from "react";
import { PageHeader } from "../components/PageHeader";
import { ThemePicker } from "../components/ThemePicker";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";

interface Eff {
  broker: string; dhan_env: string; target: string; live_trading_enabled: boolean; demo_mode: boolean; signal_max_age_s: number; note: string;
  credentials: Record<string, boolean>;
}

export default function Settings() {
  const [s, setS] = useState<Eff | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.get("/settings").then((r) => setS(r.data)).catch((e) => setError(errMsg(e))); }, []);
  const row = (k: string, v: React.ReactNode) => <tr key={k}><th scope="row" className="w-50">{k}</th><td>{v}</td></tr>;
  return (
    <div>
      <PageHeader title="Settings" subtitle="Effective configuration (read-only) and appearance." />
      {error && <div className="alert alert-danger py-2" role="alert">{error}</div>}
      <div className="card p-3 mb-3"><h6>Appearance</h6><ThemePicker /></div>
      {s && <div className="card p-3"><h6>Configuration</h6>
        <table className="table table-sm"><tbody>
          {row("Broker", s.broker)}{row("Broker environment", s.broker === "dhan" ? s.dhan_env : "n/a")}{row("Order target", <code>{s.target}</code>)}
          {row("Live trading flag", s.live_trading_enabled ? "enabled" : "disabled")}{row("Demo mode", s.demo_mode ? "on" : "off")}
          {row("Signal expiry (s)", s.signal_max_age_s)}
          {Object.entries(s.credentials).map(([k, v]) => row(k, v ? "configured" : "not set"))}
        </tbody></table>
        <div className="small text-secondary">{s.note}</div></div>}
    </div>
  );
}
