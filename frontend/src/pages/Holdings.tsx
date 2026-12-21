import { useEffect, useState } from "react";
import { DataTable, type Column } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";

interface Holding { token: string; symbol: string; quantity: number; avg_price: string }

export default function Holdings() {
  const [rows, setRows] = useState<Holding[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.get("/holdings").then((r) => setRows(r.data.items)).catch((e) => setError(errMsg(e))); }, []);
  const cols: Column<Holding>[] = [
    { key: "symbol", header: "Instrument" }, { key: "quantity", header: "Qty" }, { key: "avg_price", header: "Avg price", value: (h) => Number(h.avg_price) },
  ];
  return (
    <div>
      <PageHeader title="Holdings" subtitle="Delivery holdings as reported by the broker (read-only)." />
      <div className="card p-3"><DataTable columns={cols} rows={rows} error={error} emptyMessage="No holdings reported by the broker." /></div>
    </div>
  );
}
