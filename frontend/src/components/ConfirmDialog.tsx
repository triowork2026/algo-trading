interface Props { open: boolean; title: string; body: string; confirmLabel?: string; onConfirm: () => void; onCancel: () => void }

export function ConfirmDialog({ open, title, body, confirmLabel = "Confirm", onConfirm, onCancel }: Props) {
  if (!open) return null;
  return (
    <div className="modal d-block modal-backdrop-soft" role="dialog" aria-modal="true" onKeyDown={(e) => e.key === "Escape" && onCancel()}>
      <div className="modal-dialog modal-dialog-centered"><div className="modal-content fade-in">
        <div className="modal-header"><h5 className="modal-title">{title}</h5></div>
        <div className="modal-body">{body}</div>
        <div className="modal-footer">
          <button className="btn btn-outline-secondary" onClick={onCancel}>Cancel</button>
          <button className="btn btn-danger" onClick={onConfirm} autoFocus>{confirmLabel}</button>
        </div>
      </div></div>
    </div>
  );
}
