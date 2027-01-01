import { useEffect } from "react";
import { createPortal } from "react-dom";
import { AlertTriangle, X } from "lucide-react";
import { ButtonLoader } from "./AppLoader";

// In-app replacement for window.confirm, so confirmations match the app UI.
// Rendered in a portal on document.body: a fixed overlay inside .page-content
// is trapped by the page-enter animation and does not cover the top bar.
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
  useEffect(() => {
    if (!open) return undefined;

    const onKeyDown = (event) => {
      if (event.key === "Escape" && !busy) onCancel?.();
    };
    document.addEventListener("keydown", onKeyDown);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
    };
  }, [open, busy, onCancel]);

  if (!open) return null;

  return createPortal(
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
            {busy && <ButtonLoader />}
            {busy ? "Working..." : confirmLabel}
          </button>
        </div>
      </div>
    </div>,
    document.body
  );
}
