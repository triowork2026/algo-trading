import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext";
import { ThemePicker } from "../components/ThemePicker";

export const NAV: { path: string; label: string; phase: string }[] = [
  { path: "/", label: "Dashboard", phase: "Phase 1" },
  { path: "/market-watch", label: "Market Watch", phase: "Phase 2" },
  { path: "/strategies", label: "Strategies", phase: "Phase 3" },
  { path: "/strategy-builder", label: "Strategy Builder", phase: "Phase 3" },
  { path: "/python-editor", label: "Python Strategy Editor", phase: "Phase 3" },
  { path: "/backtesting", label: "Backtesting", phase: "Phase 4" },
  { path: "/paper-trading", label: "Paper Trading", phase: "Phase 4" },
  { path: "/live-trading", label: "Live Trading", phase: "Phase 5" },
  { path: "/orders", label: "Orders", phase: "Phase 5" },
  { path: "/positions", label: "Positions", phase: "Phase 5" },
  { path: "/holdings", label: "Holdings", phase: "Phase 5" },
  { path: "/trade-history", label: "Trade History", phase: "Phase 5" },
  { path: "/risk", label: "Risk Management", phase: "Phase 4" },
  { path: "/reports", label: "Reports", phase: "Phase 6" },
  { path: "/broker", label: "Broker Connection", phase: "Phase 2" },
  { path: "/system", label: "System Monitoring", phase: "Phase 6" },
  { path: "/settings", label: "Settings", phase: "Phase 6" },
];

export default function AppLayout() {
  const { email, logout } = useAuth();
    return (
    <div className="d-flex vh-100">
      <nav className="sidebar border-end p-2 overflow-auto" aria-label="Main">
        <div className="brand">ALGOTRADE</div>
        <ul className="nav nav-pills flex-column">
          {NAV.map((n) => (
            <li key={n.path} className="nav-item">
              <NavLink to={n.path} end={n.path === "/"} className="nav-link py-1">{n.label}</NavLink>
            </li>))}
        </ul>
      </nav>
      <div className="flex-grow-1 d-flex flex-column overflow-hidden">
        <header className="topbar d-flex justify-content-end align-items-center gap-2 border-bottom p-2">
          <span className="small text-secondary">{email}</span>
          <ThemePicker />
          <button className="btn btn-sm btn-outline-secondary" onClick={logout}>Sign out</button>
        </header>
        <main className="p-3 overflow-auto"><Outlet /></main>
      </div>
    </div>
  );
}
