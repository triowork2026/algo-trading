import { useEffect, useState } from "react";
import { DataTable, type Column } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { api } from "../services/api";
import { errMsg } from "../types/strategy";
import { pnlCls, type TradeRow } from "../types/trading";

export default function TradeHistory() {
  const [rows, setRows] = useState<TradeRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.get("/trades", { params: { page_size: 100 } }).then((r) => setRows(r.data.items)).catch((e) => setError(errMsg(e))); }, []);
  const cols: Column<TradeRow>[] = [
    { key: "executed_at", header: "Time", render: (t) => new Date(t.executed_at).toLocaleString() },
    { key: "symbol", header: "Instrument" }, { key: "side", header: "Side" }, { key: "quantity", header: "Qty" },
    { key: "price", header: "Price", value: (t) => Number(t.price) },
    { key: "realized_pnl", header: "Realized P&L (gross)", value: (t) => Number(t.realized_pnl), render: (t) => <span className={pnlCls(t.realized_pnl)}>{t.realized_pnl}</span> },
  ];
  return (
    <div>
      <PageHeader title="Trade History" subtitle="Executions reported by the broker. Paper trades are kept separately." />
      <div className="card p-3"><DataTable columns={cols} rows={rows} error={error} emptyMessage="No executions yet." /></div>
    </div>
  );
}
