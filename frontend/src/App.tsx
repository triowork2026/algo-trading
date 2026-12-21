import { Navigate, Route, Routes } from "react-router-dom";
import { Loading } from "./components/StateViews";
import { useAuth } from "./contexts/AuthContext";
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
        <Route path="/python-editor" element={<PythonEditor />} />
        <Route path="/backtesting" element={<Backtesting />} />
        <Route path="/paper-trading" element={<PaperTrading />} />
        <Route path="/risk" element={<Risk />} />
        {NAV.filter((n) => !["/", "/strategies", "/strategy-builder", "/python-editor", "/backtesting", "/paper-trading", "/risk"].includes(n.path)).map((n) => (
          <Route key={n.path} path={n.path} element={<Placeholder title={n.label} phase={n.phase} />} />))}
      </Route>
      <Route path="*" element={<Navigate to="/" />} />
    </Routes>
  );
}
