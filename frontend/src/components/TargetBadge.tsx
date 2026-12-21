/** Always shows where orders go. Real money only when target is "production". */
export function TargetBadge({ target }: { target: string | undefined }) {
  if (!target) return null;
  const prod = target === "production";
  return (
    <div className={`alert ${prod ? "alert-danger" : "alert-info"} py-2 small`} role="status">
      {prod ? <b>LIVE PRODUCTION: orders use real money.</b> : <b>{target === "mock" ? "Demo (mock broker)" : "Broker sandbox"}: no real money moves.</b>}
      {" "}Target: <code>{target}</code>
    </div>
  );
}
