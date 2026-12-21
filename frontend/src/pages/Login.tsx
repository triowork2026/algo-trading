import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { Icon } from "../components/Icon";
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
    <div className="auth">
      <section className="auth-hero" aria-hidden="true">
        <div className="d-flex align-items-center gap-2">
          <div className="brand-mark"><Icon name="trend" size={17} /></div>
          <div className="brand-name">ALGOTRADE</div>
        </div>
        <div>
          <h1>Systematic trading, under control.</h1>
          <p className="mt-3">Design, test and supervise rule-based strategies with institutional-grade risk controls built in.</p>
          <ul className="auth-points">
            <li><span className="pt"><Icon name="flask" /></span><span><b>Backtest with real costs</b>Slippage, brokerage and charges modelled in every run.</span></li>
            <li><span className="pt"><Icon name="shield" /></span><span><b>Risk-first execution</b>Backend-enforced limits and an emergency kill switch.</span></li>
            <li><span className="pt"><Icon name="paper" /></span><span><b>Paper before live</b>Validate strategies on simulated fills first.</span></li>
          </ul>
        </div>
        <div className="legal">Trading involves risk. Backtested and simulated results are not indicative of future performance.</div>
      </section>
      <section className="auth-panel">
        <div className="auth-theme"><ThemePicker /></div>
        <form onSubmit={submit} className="auth-form">
          <h2>Welcome back</h2>
          <p className="text-secondary mb-4">Sign in to AlgoTrade Platform</p>
          {error && <div className="alert alert-danger py-2" role="alert">{error}</div>}
          <label className="form-label" htmlFor="email">Email</label>
          <div className="input-icon mb-3"><Icon name="mail" />
            <input id="email" className="form-control" type="email" autoComplete="username" placeholder="you@company.com" value={email} onChange={(e) => setEmail(e.target.value)} required /></div>
          <label className="form-label" htmlFor="password">Password</label>
          <div className="input-icon mb-4"><Icon name="lock" />
            <input id="password" className="form-control" type="password" autoComplete="current-password" placeholder="••••••••" value={password} onChange={(e) => setPassword(e.target.value)} required /></div>
          <button className="btn btn-primary w-100 py-2" disabled={busy}>{busy ? <><span className="spinner" style={{ width: 14, height: 14 }} /> Signing in…</> : "Sign in"}</button>
        </form>
      </section>
    </div>
  );
}
