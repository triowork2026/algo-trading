import type { ReactNode } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { Loading } from "./components/StateViews";
import { useAuth } from "./contexts/AuthContext";
import { useHealth } from "./hooks/useHealth";
import AppLayout, { NAV } from "./layouts/AppLayout";
import Dashboard from "./pages/Dashboard";
import Login from "./pages/Login";
import Placeholder from "./pages/Placeholder";
import PythonEditor from "./pages/PythonEditor";
import StrategyBuilder from "./pages/StrategyBuilder";
import Strategies from "./pages/Strategies";
import Backtesting from "./pages/Backtesting";
import PaperTrading from "./pages/PaperTrading";
import Risk from "./pages/Risk";
import LiveTrading from "./pages/LiveTrading";
import Orders from "./pages/Orders";
import Positions from "./pages/Positions";
import Holdings from "./pages/Holdings";
import TradeHistory from "./pages/TradeHistory";
import Reports from "./pages/Reports";
import SystemMonitoring from "./pages/SystemMonitoring";
import Settings from "./pages/Settings";
import BrokerConnection from "./pages/BrokerConnection";
import MarketWatch from "./pages/MarketWatch";

/** The Python editor exists only when the server has PYTHON_UI_ENABLED=true; otherwise the URL redirects away. */
function PythonGate({ children }: { children: ReactNode }) {
  const { health } = useHealth(60000);
  if (!health) return <Loading />;
  return health.python_ui_enabled === true ? <>{children}</> : <Navigate to="/strategies" replace />;
}

export default function App() {
  const { email, loading } = useAuth();
  if (loading) return <Loading />;
  return (
    <Routes>
      <Route path="/login" element={email ? <Navigate to="/" /> : <Login />} />
      <Route element={email ? <AppLayout /> : <Navigate to="/login" />}>
        <Route index element={<Dashboard />} />
        <Route path="/strategies" element={<Strategies />} />
        <Route path="/strategy-builder" element={<StrategyBuilder />} />
        <Route path="/python-editor" element={<PythonGate><PythonEditor /></PythonGate>} />
        <Route path="/backtesting" element={<Backtesting />} />
        <Route path="/paper-trading" element={<PaperTrading />} />
        <Route path="/risk" element={<Risk />} />
        <Route path="/live-trading" element={<LiveTrading />} />
        <Route path="/orders" element={<Orders />} />
        <Route path="/positions" element={<Positions />} />
        <Route path="/holdings" element={<Holdings />} />
        <Route path="/trade-history" element={<TradeHistory />} />
        <Route path="/reports" element={<Reports />} />
        <Route path="/system" element={<SystemMonitoring />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/broker" element={<BrokerConnection />} />
        <Route path="/market-watch" element={<MarketWatch />} />
        {NAV.filter((n) => !["/", "/strategies", "/strategy-builder", "/python-editor", "/backtesting", "/paper-trading", "/risk", "/live-trading", "/orders", "/positions", "/holdings", "/trade-history", "/reports", "/system", "/settings", "/broker", "/market-watch"].includes(n.path)).map((n) => (
          <Route key={n.path} path={n.path} element={<Placeholder title={n.label} phase={n.phase} />} />))}
      </Route>
      <Route path="*" element={<Navigate to="/" />} />
    </Routes>
  );
}
