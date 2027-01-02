import { useEffect, useId, useState } from "react";
import { createPortal } from "react-dom";
import { Info, X } from "lucide-react";

// Characters shown in the small hover preview. The full text is only in
// the card that opens on click.
const PREVIEW_CHARS = 56;

function previewOf(text) {
  const clean = String(text || "").replace(/\s+/g, " ").trim();
  if (!clean) return "";
  if (clean.length <= PREVIEW_CHARS) return clean;
  return `${clean.slice(0, PREVIEW_CHARS).trimEnd()}...`;
}

/**
 * Small info button used next to headings and instructions.
 * - Hover: shows a short preview of the text, cut off with "...".
 * - Click: opens a popup card (portal on document.body) with the full text.
 *   The card has a Close button (X and bottom button). A click outside the
 *   card, or Escape, also closes it.
 *
 * Props:
 *   title     - heading of the popup card
 *   text      - main paragraph, also used for the hover preview
 *   sections  - optional list; each item is a string or [boldTerm, rest]
 *   label     - accessible label for the button
 */
export default function InfoTip({
  title = "Information",
  text = "",
  sections = [],
  label,
  className = "",
}) {
  const [open, setOpen] = useState(false);
  const titleId = useId();

  useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (event) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open]);

  const preview = previewOf(text);
  const hasSections = Array.isArray(sections) && sections.length > 0;

  return (
    <>
      <span className={`info-tip ${open ? "is-open" : ""} ${className}`.trim()}>
        <button
          type="button"
          className="info-tip-btn"
          aria-label={label || `More information: ${title}`}
          aria-haspopup="dialog"
          onClick={() => setOpen(true)}
        >
          <Info size={13} />
        </button>
        <span className="info-tip-bubble" role="tooltip">
          {preview || title}
        </span>
      </span>

      {open &&
        createPortal(
          <div
            className="info-pop-overlay"
            role="presentation"
            onClick={() => setOpen(false)}
          >
            <div
              className="info-pop-card"
              role="dialog"
              aria-modal="true"
              aria-labelledby={titleId}
              onClick={(event) => event.stopPropagation()}
            >
              <div className="info-pop-header">
                <span className="info-pop-icon">
                  <Info size={17} />
                </span>
                <h2 id={titleId}>{title}</h2>
                <button
                  type="button"
                  className="info-pop-close"
                  aria-label="Close info"
                  onClick={() => setOpen(false)}
                >
                  <X size={16} />
                </button>
              </div>

              <div className="info-pop-body">
                {text && <p>{text}</p>}
                {hasSections && (
                  <ul className="info-pop-list">
                    {sections.map((section, index) => {
                      if (Array.isArray(section)) {
                        return (
                          <li key={index}>
                            <strong>{section[0]}</strong> {section[1]}
                          </li>
                        );
                      }
                      return <li key={index}>{section}</li>;
                    })}
                  </ul>
                )}
              </div>

              <div className="info-pop-actions">
                <button
                  type="button"
                  className="info-pop-done"
                  onClick={() => setOpen(false)}
                >
                  Close
                </button>
              </div>
            </div>
          </div>,
          document.body
        )}
    </>
  );
}
