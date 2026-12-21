import { Icon } from "../components/Icon";
import { NAV } from "../layouts/AppLayout";
import { PageHeader } from "../components/PageHeader";

export default function Placeholder({ title, phase }: { title: string; phase: string }) {
  const icon = NAV.find((n) => n.label === title)?.icon ?? "clock";
  return (
    <div>
      <PageHeader title={title} />
      <div className="card">
        <div className="empty-state" style={{ padding: "4.5rem 1rem" }}>
          <div className="icon"><Icon name={icon} /></div>
          <h6>{title} is on the roadmap</h6>
          <div>Not implemented yet — scheduled for {phase}.</div>
          <span className="badge text-bg-secondary mt-3">{phase}</span>
        </div>
      </div>
    </div>
  );
}
