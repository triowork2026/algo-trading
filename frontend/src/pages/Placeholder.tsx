export default function Placeholder({ title, phase }: { title: string; phase: string }) {
  return (
    <div>
      <h4>{title}</h4>
      <div className="text-secondary p-4 text-center border rounded">Not implemented yet — scheduled for {phase}.</div>
    </div>
  );
}
