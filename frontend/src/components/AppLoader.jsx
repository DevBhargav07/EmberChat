import "../styles/loader.css";

// Same speech bubble as the app logo (chat.svg), with the outline path.
const BUBBLE_PATH =
  "M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z";

/**
 * Central chat-bubble loader. The outer line draws around the bubble, then
 * the three dots appear. Every loading state in the app uses this component.
 *
 * variant:
 *   "line"   - outline only (default)
 *   "bubble" - blue filled bubble with a white line
 * tone:
 *   "auto"   - logo blue on light theme, white on dark theme
 *   "light"  - always white (dark backgrounds and coloured buttons)
 */
export default function AppLoader({
  variant = "line",
  size = 64,
  label = "",
  tone = "auto",
  className = "",
}) {
  const toneClass = tone === "light" ? "tone-light" : "";

  return (
    <div
      className={`app-loader variant-${variant} ${toneClass} ${className}`.trim()}
      role="status"
      aria-live="polite"
      aria-label={label || "Loading"}
    >
      <svg
        className="app-loader-icon"
        viewBox="0 0 24 24"
        width={size}
        height={size}
        fill="none"
        aria-hidden="true"
      >
        <path className="app-loader-bubble" pathLength="1" d={BUBBLE_PATH} />
        <circle className="app-loader-dot dot-1" cx="9" cy="12" r="1" />
        <circle className="app-loader-dot dot-2" cx="12" cy="12" r="1" />
        <circle className="app-loader-dot dot-3" cx="15" cy="12" r="1" />
      </svg>
      {label && <span className="app-loader-label">{label}</span>}
    </div>
  );
}

/**
 * Centred loader for a page or a panel. Use `compact` inside cards,
 * dialogs and lists where the full page height is too much.
 */
export function PageLoader({ label = "Loading...", compact = false, className = "" }) {
  return (
    <div className={`page-loader ${compact ? "compact" : ""} ${className}`.trim()}>
      <AppLoader size={compact ? 52 : 76} label={label} />
    </div>
  );
}

/** Small white loader for the submit button of a busy form or dialog. */
export function ButtonLoader() {
  return <AppLoader size={16} label="" tone="light" className="btn-loader" />;
}
