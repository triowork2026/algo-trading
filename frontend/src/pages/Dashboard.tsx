import { Link } from "react-router-dom";
import { Icon, type IconName } from "../components/Icon";
import { PageHeader } from "../components/PageHeader";
import { StatusBadge } from "../components/StatusBadge";
import { useHealth } from "../hooks/useHealth";

export default function Dashboard() {
  const { health, error } = useHealth();
  const apiOk = error ? false : health ? true : null;
  const live = health?.live_trading_enabled;
  const tile = (label: string, icon: IconName, value: string, cls: string, hint: string) => (
    <div className="col-sm-6 col-xl-3"><div className="card stat-card">
      <div className="label">{label}<span className="stat-icon"><Icon name={icon} /></span></div>
      <div className={`value ${cls}`} style={{ fontSize: "1.25rem" }}>{value}</div><div className="hint">{hint}</div>
    </div></div>
  );
  const shortcut = (to: string, icon: IconName, title: string, text: string) => (
    <div className="col-md-6 col-xl-3" key={to}><Link to={to} className="card p-3 h-100 text-reset d-block" style={{ transition: "border-color .15s, transform .15s" }}
      onMouseEnter={(e) => (e.currentTarget.style.borderColor = "var(--at-accent)")} onMouseLeave={(e) => (e.currentTarget.style.borderColor = "")}>
      <span className="stat-icon mb-3" style={{ marginLeft: 0 }}><Icon name={icon} /></span>
      <div className="fw-semibold">{title}</div><div className="small text-secondary mt-1">{text}</div></Link></div>
  );
  return (
    <div>
      <PageHeader title="Dashboard" subtitle="Platform health and quick access to your strategy workflow." />
      {health?.demo_mode && <div className="alert alert-warning">DEMO MODE: any data shown is not real market or account data.</div>}
      <div className="row g-3 mb-4">
        {tile("API", "server", apiOk === null ? "Checking…" : apiOk ? "Operational" : "Unreachable", apiOk === false ? "pnl-down" : apiOk ? "pnl-up" : "", "Backend service")}
        {tile("Database", "database", health ? (health.database ? "Connected" : "Down") : "Checking…", health && !health.database ? "pnl-down" : health ? "pnl-up" : "", "Primary datastore")}
        {tile("Live trading", "bolt", live ? "Enabled" : "Disabled", live ? "pnl-down" : "", live ? "Real orders can be sent" : "Orders are never sent to a broker")}
        {tile("Mode", "shield", health?.demo_mode ? "Demo" : "Standard", "", "Environment profile")}
      </div>
      <div className="card p-3 mb-4">
        <h6>System status</h6>
        <div><StatusBadge label="API" ok={apiOk} /><StatusBadge label="Database" ok={health ? health.database : null} />
          <span className={`badge text-bg-${live ? "danger" : "secondary"}`}>Live trading: {live ? "ENABLED" : "disabled"}</span></div>
      </div>
      <h6 className="mb-3">Get started</h6>
      <div className="row g-3 mb-4">
        {shortcut("/strategy-builder", "blocks", "Build a strategy", "Compose entry and exit rules visually.")}
        {shortcut("/backtesting", "flask", "Backtest", "Replay history with realistic costs and slippage.")}
        {shortcut("/paper-trading", "paper", "Paper trade", "Run strategies on simulated fills.")}
        {shortcut("/risk", "shield", "Set risk limits", "Configure limits and the kill switch.")}
      </div>
      <p className="text-secondary small">Broker, market feed and P&amp;L widgets arrive with the broker and market data phases. No figures are shown until real or clearly labelled demo data exists.</p>
    </div>
  );
}
