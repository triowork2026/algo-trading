import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { ThemePicker } from "../components/ThemePicker";
import { useAuth } from "../contexts/AuthContext";

export default function Login() {
  const { login } = useAuth();
  const nav = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try { await login(email, password); nav("/"); }
    catch { setError("Login failed. Check your credentials or try again later."); }
    finally { setBusy(false); }
  }

  return (
    <div className="login-bg d-flex vh-100 align-items-center justify-content-center flex-column gap-3">
      <form onSubmit={submit} className="card p-4" style={{ width: 360 }}>
        <h4 className="mb-3">AlgoTrade Platform</h4>
        {error && <div className="alert alert-danger py-2" role="alert">{error}</div>}
        <label className="form-label" htmlFor="email">Email</label>
        <input id="email" className="form-control mb-2" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
        <label className="form-label" htmlFor="password">Password</label>
        <input id="password" className="form-control mb-3" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        <button className="btn btn-primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
      </form>
      <ThemePicker />
    </div>
  );
}
