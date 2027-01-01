import { toast } from "sonner";

// One place for every in-app notification.
//
// Every notification has the same layout: a title, an optional one-line
// description, a type icon, a coloured side bar and a close button. Screens
// call notify.success/error/warning/info instead of toast directly, so a new
// notification automatically looks the same as the others.

const DURATION_MS = {
  success: 3500,
  info: 3500,
  warning: 5500,
  error: 6000,
};

function show(kind, title, options = {}) {
  const { description, duration, id, action, ...rest } = options || {};
  return toast[kind](title, {
    id,
    description,
    duration: duration ?? DURATION_MS[kind],
    closeButton: true,
    className: "app-toast",
    ...(action ? { action } : {}),
    ...rest,
  });
}

export const notify = {
  success: (title, options) => show("success", title, options),
  info: (title, options) => show("info", title, options),
  warning: (title, options) => show("warning", title, options),
  error: (title, options) => show("error", title, options),
  dismiss: (id) => toast.dismiss(id),
};

export default notify;
