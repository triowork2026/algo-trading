import { useMemo, useState, type ReactNode } from "react";
import { Icon } from "./Icon";
import { Empty, ErrorState, Loading } from "./StateViews";

export interface Column<T> { key: string; header: string; render?: (row: T) => ReactNode; value?: (row: T) => string | number }
interface Props<T> {
  columns: Column<T>[]; rows: T[] | null; error?: string | null; pageSize?: number; emptyMessage?: string;
}

/** Reusable table: search, sort, pagination, loading/error/empty states. */
export function DataTable<T>({ columns, rows, error, pageSize = 10, emptyMessage = "No data" }: Props<T>) {
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{ key: string; dir: 1 | -1 } | null>(null);
  const [page, setPage] = useState(0);
  const val = (c: Column<T>, r: T) => (c.value ? c.value(r) : String((r as Record<string, unknown>)[c.key] ?? ""));

  const view = useMemo(() => {
    let out = rows ?? [];
    if (q) out = out.filter((r) => columns.some((c) => String(val(c, r)).toLowerCase().includes(q.toLowerCase())));
    if (sort) {
      const c = columns.find((x) => x.key === sort.key)!;
      out = [...out].sort((a, b) => (val(c, a) > val(c, b) ? 1 : val(c, a) < val(c, b) ? -1 : 0) * sort.dir);
    }
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, q, sort, columns]);

  if (error) return <ErrorState message={error} />;
  if (rows === null) return <Loading />;
  const pages = Math.max(1, Math.ceil(view.length / pageSize));
  const cur = Math.min(page, pages - 1);

  return (
    <div>
      <div className="table-search"><Icon name="search" />
        <input className="form-control form-control-sm" placeholder="Search…" value={q}
          onChange={(e) => { setQ(e.target.value); setPage(0); }} aria-label="Search" /></div>
      {view.length === 0 ? <Empty message={emptyMessage} /> : (
        <div className="table-wrap"><table className="table table-hover align-middle">
          <thead><tr>{columns.map((c) => (
            <th key={c.key} role="button" onClick={() => setSort({ key: c.key, dir: sort?.key === c.key && sort.dir === 1 ? -1 : 1 })}>
              {c.header}{sort?.key === c.key ? (sort.dir === 1 ? " ▲" : " ▼") : ""}
            </th>))}</tr></thead>
          <tbody>{view.slice(cur * pageSize, (cur + 1) * pageSize).map((r, i) => (
            <tr key={i}>{columns.map((c) => <td key={c.key}>{c.render ? c.render(r) : val(c, r)}</td>)}</tr>))}</tbody>
        </table></div>)}
      <div className="table-foot">
        <span>{view.length} rows</span>
        <span className="d-inline-flex align-items-center gap-2">
          <button className="btn btn-sm btn-outline-secondary" disabled={cur === 0} onClick={() => setPage(cur - 1)}>Prev</button>
          {cur + 1} / {pages}
          <button className="btn btn-sm btn-outline-secondary" disabled={cur >= pages - 1} onClick={() => setPage(cur + 1)}>Next</button>
        </span>
      </div>
    </div>
  );
}
