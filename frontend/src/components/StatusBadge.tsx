export function StatusBadge({ label, ok }: { label: string; ok: boolean | null }) {
  const cls = ok === null ? "secondary" : ok ? "success" : "danger";
  return <span className={`badge text-bg-${cls} me-2`}>{label}: {ok === null ? "unknown" : ok ? "OK" : "DOWN"}</span>;
}
