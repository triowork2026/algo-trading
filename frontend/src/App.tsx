import { Navigate, Route, Routes } from "react-router-dom";
import { Loading } from "./components/StateViews";
import { useAuth } from "./contexts/AuthContext";
import AppLayout, { NAV } from "./layouts/AppLayout";
import Dashboard from "./pages/Dashboard";
import Login from "./pages/Login";
import Placeholder from "./pages/Placeholder";

export default function App() {
  const { email, loading } = useAuth();
  if (loading) return <Loading />;
  return (
    <Routes>
      <Route path="/login" element={email ? <Navigate to="/" /> : <Login />} />
      <Route element={email ? <AppLayout /> : <Navigate to="/login" />}>
        <Route index element={<Dashboard />} />
        {NAV.filter((n) => n.path !== "/").map((n) => (
          <Route key={n.path} path={n.path} element={<Placeholder title={n.label} phase={n.phase} />} />))}
      </Route>
      <Route path="*" element={<Navigate to="/" />} />
    </Routes>
  );
}
