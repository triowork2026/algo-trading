import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { DataTable, type Column } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { useHealth } from "../hooks/useHealth";
import { api } from "../services/api";
import { errMsg, type StrategyRow } from "../types/strategy";

export default function Strategies() {
  const [rows, setRows] = useState<StrategyRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<StrategyRow | null>(null);
  const pythonOn = useHealth(60000).health?.python_ui_enabled === true;

  const load = useCallback(() => {
    api.get("/strategies", { params: { page_size: 100 } }).then((r) => { setRows(r.data.items); setError(null); }).catch((e) => setError(errMsg(e)));
  }, []);
  useEffect(load, [load]);

  async function act(s: StrategyRow, action: string) {
    try { await api.post(`/strategies/${s.id}/${action}`); load(); } catch (e) { setError(errMsg(e)); }
  }

  const cols: Column<StrategyRow>[] = [
    { key: "name", header: "Name" }, { key: "kind", header: "Type" }, { key: "execution_mode", header: "Mode" },
    { key: "version", header: "Version", render: (s) => `v${s.version}`, value: (s) => s.version ?? 0 },
    { key: "status", header: "Status", render: (s) => <span className={`badge text-bg-${s.status === "running" ? "success" : s.status === "paused" ? "warning" : "secondary"}`}>{s.status}</span> },
    { key: "actions", header: "", value: () => "", render: (s) => (
      <div className="d-flex gap-1">
        {s.status === "inactive" && <button className="btn btn-sm btn-primary" onClick={() => setConfirm(s)}>Activate</button>}
        {s.status === "running" && <button className="btn btn-sm btn-outline-warning" onClick={() => act(s, "pause")}>Pause</button>}
        {s.status === "paused" && <button className="btn btn-sm btn-outline-success" onClick={() => act(s, "resume")}>Resume</button>}
        {s.status !== "inactive" && <button className="btn btn-sm btn-outline-secondary" onClick={() => act(s, "deactivate")}>Deactivate</button>}
      </div>) },
  ];

  return (
    <div>
      <PageHeader title="Strategies" subtitle={pythonOn ? "Manage, activate and monitor your visual and Python strategies." : "Manage, activate and monitor your strategies."}
        actions={<><Link className="btn btn-primary" to="/strategy-builder">New visual strategy</Link>
          {pythonOn && <Link className="btn btn-outline-secondary" to="/python-editor">New Python strategy</Link>}</>} />
      <div className="card p-3"><DataTable columns={cols} rows={pythonOn || !rows ? rows : rows.filter((s) => s.kind !== "python")} error={error} emptyMessage="No strategies yet. Create one with the builder." /></div>
      <ConfirmDialog open={!!confirm} title="Activate strategy"
        body={`Activate "${confirm?.name}" in ${confirm?.execution_mode} mode? Signals will be generated; no live orders are placed by this action.`}
        confirmLabel="Activate" onCancel={() => setConfirm(null)} onConfirm={() => { const s = confirm!; setConfirm(null); act(s, "activate"); }} />
    </div>
  );
}
