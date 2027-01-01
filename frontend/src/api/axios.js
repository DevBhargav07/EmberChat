import axios from "axios";
import { getToken, clearAuth } from "../auth/authStore";
import { notify } from "../lib/notify";

// 👉 CHANGE THIS to your FastAPI backend's base URL
export const BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

// The ONE axios instance for the whole app. Use this everywhere; don't create
// a second client with its own token handling (it will drift).
const api = axios.create({
  baseURL: BASE_URL,
  // A cloud server may need some seconds to wake up (cold start). 15s was
  // too short: the first login attempts timed out before the API answered.
  timeout: 30000,
  headers: {
    "Content-Type": "application/json",
  },
});

// ---- Attach the access token to every outgoing request ----
api.interceptors.request.use((config) => {
  const token = getToken();
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

// ---- Expired / invalid token -> clear the session and go to the login page ----
// This backend issues a single access token and has no /auth/refresh endpoint,
// so there is nothing to refresh: on 401 we just drop the stale session.
let redirecting = false;

api.interceptors.response.use(
  (response) => response,
  (error) => {
    const status = error.response?.status;
    const url = error.config?.url || "";
    const isAuthCall =
      url.includes("/auth/login") ||
      url.includes("/auth/register") ||
      url.includes("/auth/password-reset");

    if (status === 401 && !isAuthCall && !redirecting) {
      redirecting = true;
      clearAuth();
      notify.warning("Session expired", { description: "Please sign in again." });
      if (!window.location.pathname.startsWith("/login")) {
        window.location.assign("/login");
      }
      setTimeout(() => {
        redirecting = false;
      }, 1000);
    }

    return Promise.reject(error);
  }
);

export default api;
