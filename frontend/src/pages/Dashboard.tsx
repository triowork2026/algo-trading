import { StatusBadge } from "../components/StatusBadge";
import { useHealth } from "../hooks/useHealth";

export default function Dashboard() {
  const { health, error } = useHealth();
  return (
    <div>
      <h4>Dashboard</h4>
      {health?.demo_mode && <div className="alert alert-warning py-2">DEMO MODE: any data shown is not real market or account data.</div>}
      <div className="card p-3 mb-3">
        <h6>System status</h6>
        <div>
          <StatusBadge label="API" ok={error ? false : health ? true : null} />
          <StatusBadge label="Database" ok={health ? health.database : null} />
          <span className={`badge text-bg-${health?.live_trading_enabled ? "danger" : "secondary"}`}>
            Live trading: {health?.live_trading_enabled ? "ENABLED" : "disabled"}
          </span>
        </div>
      </div>
      <p className="text-secondary">Broker, market feed, strategy engine and P&amp;L widgets arrive with the broker and market data phases. No figures are shown until real or clearly labelled demo data exists.</p>
    </div>
  );
}
