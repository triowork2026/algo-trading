import { useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext";
import { Icon, type IconName } from "../components/Icon";
import { ThemePicker } from "../components/ThemePicker";
import { useHealth } from "../hooks/useHealth";

interface NavItem { path: string; label: string; phase: string; icon: IconName; group: string; ready: boolean; pythonOnly?: boolean }

export const NAV: NavItem[] = [
  { path: "/", label: "Dashboard", phase: "Phase 1", icon: "dashboard", group: "Overview", ready: true },
  { path: "/market-watch", label: "Market Watch", phase: "Phase 2", icon: "chart", group: "Overview", ready: true },
  { path: "/strategies", label: "Strategies", phase: "Phase 3", icon: "strategy", group: "Strategies", ready: true },
  { path: "/strategy-builder", label: "Strategy Builder", phase: "Phase 3", icon: "blocks", group: "Strategies", ready: true },
  { path: "/python-editor", label: "Python Strategy Editor", phase: "Phase 3", icon: "code", group: "Strategies", ready: true, pythonOnly: true },
  { path: "/backtesting", label: "Backtesting", phase: "Phase 4", icon: "flask", group: "Trading", ready: true },
  { path: "/paper-trading", label: "Paper Trading", phase: "Phase 4", icon: "paper", group: "Trading", ready: true },
  { path: "/live-trading", label: "Live Trading", phase: "Phase 5", icon: "bolt", group: "Trading", ready: true },
  { path: "/orders", label: "Orders", phase: "Phase 5", icon: "list", group: "Portfolio", ready: true },
  { path: "/positions", label: "Positions", phase: "Phase 5", icon: "layers", group: "Portfolio", ready: true },
  { path: "/holdings", label: "Holdings", phase: "Phase 5", icon: "briefcase", group: "Portfolio", ready: true },
  { path: "/trade-history", label: "Trade History", phase: "Phase 5", icon: "history", group: "Portfolio", ready: true },
  { path: "/risk", label: "Risk Management", phase: "Phase 4", icon: "shield", group: "Control", ready: true },
  { path: "/reports", label: "Reports", phase: "Phase 6", icon: "report", group: "Control", ready: true },
  { path: "/broker", label: "Broker Connection", phase: "Phase 2", icon: "plug", group: "System", ready: true },
  { path: "/system", label: "System Monitoring", phase: "Phase 6", icon: "pulse", group: "System", ready: true },
  { path: "/settings", label: "Settings", phase: "Phase 6", icon: "gear", group: "System", ready: true },
];

export default function AppLayout() {
  const { email, logout } = useAuth();
  const { health, error } = useHealth();
  const { pathname } = useLocation();
  const cur = NAV.find((n) => (n.path === "/" ? pathname === "/" : pathname.startsWith(n.path)));
  const pythonOn = health?.python_ui_enabled === true;           // hidden until the server says it is on
  const items = NAV.filter((n) => !n.pythonOnly || pythonOn);
  const groups = [...new Set(items.map((n) => n.group))];
  const apiOk = error ? false : health ? true : null;
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("sidebar-collapsed") === "1");
  const toggle = () => setCollapsed((c) => { localStorage.setItem("sidebar-collapsed", c ? "0" : "1"); return !c; });

  return (
    <div className="app-shell">
      <nav className={`sidebar${collapsed ? " collapsed" : ""}`} aria-label="Main">
        <div className="brand">
          <div className="brand-mark"><Icon name="trend" size={17} /></div>
          <div className="brand-text"><div className="brand-name">ALGOTRADE</div><div className="brand-sub">Trading Platform</div></div>
        </div>
        <div className="sidebar-scroll">
          {groups.map((g) => (
            <div className="nav-group" key={g}>
              <div className="nav-group-label">{g}</div>
              {items.filter((n) => n.group === g).map((n) => (
                <NavLink key={n.path} to={n.path} end={n.path === "/"} className="nav-link" title={collapsed ? n.label : undefined} aria-label={n.label}>
                  <Icon name={n.icon} /><span className="nav-text">{n.label}</span>{!n.ready && <span className="nav-soon">Soon</span>}
                </NavLink>))}
            </div>))}
        </div>
        <div className="sidebar-foot">
          <span className={`dot ${apiOk === null ? "" : apiOk ? "ok" : "bad"}`} title={apiOk === null ? "Checking services" : apiOk ? "API reachable" : "API unreachable"} />
          <span className="foot-text">{apiOk === null ? "Checking services…" : apiOk ? "API reachable" : "API unreachable"}</span>
          <button className="sidebar-toggle" onClick={toggle} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!collapsed}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}><Icon name="chevron" size={14} /></button>
        </div>
      </nav>
      <div className="main-col">
        <header className="topbar">
          <div className="crumbs"><span>{cur?.group ?? "AlgoTrade"}</span><Icon name="chevron" size={12} /><b>{cur?.label ?? "Page"}</b></div>
          <div className="topbar-right">
            {health?.demo_mode && <span className="mode-pill"><span className="dot" style={{ background: "var(--at-warn)" }} />Demo mode</span>}
            <ThemePicker />
            <div className="user-chip">
              <div className="avatar" aria-hidden="true">{(email ?? "?").charAt(0).toUpperCase()}</div>
              <span className="user-email">{email}</span>
            </div>
            <button className="btn btn-sm btn-outline-secondary" onClick={logout}><Icon name="logout" size={14} />Sign out</button>
          </div>
        </header>
        <main className="content"><div className="content-inner fade-in" key={pathname}><Outlet /></div></main>
      </div>
    </div>
  );
}
