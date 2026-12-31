import { AlertTriangle, X } from "lucide-react";

// In-app replacement for window.confirm, so confirmations match the app UI.
export default function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  tone = "danger",
  busy = false,
  onConfirm,
  onCancel,
}) {
  if (!open) return null;

  return (
    <div
      className="modal-overlay confirm-overlay"
      onClick={busy ? undefined : onCancel}
      role="presentation"
    >
      <div
        className="confirm-card"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onClick={(e) => e.stopPropagation()}
      >
        <div className={`confirm-icon confirm-icon-${tone}`}>
          <AlertTriangle size={20} />
        </div>
        <div className="confirm-body">
          <h2>{title}</h2>
          {message && <p>{message}</p>}
        </div>
        <button
          type="button"
          className="modal-close-btn confirm-close"
          onClick={onCancel}
          disabled={busy}
          aria-label="Close"
        >
          <X size={16} />
        </button>
        <div className="confirm-actions">
          <button
            type="button"
            className="modal-btn-secondary"
            onClick={onCancel}
            disabled={busy}
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            className={`confirm-btn confirm-btn-${tone}`}
            onClick={onConfirm}
            disabled={busy}
          >
            {busy ? "Working..." : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
