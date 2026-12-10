import axios from "axios";

// 👉 CHANGE THIS to your FastAPI backend's base URL
export const BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

// The ONE axios instance for the whole app. Use this everywhere; don't create
// a second client with its own token handling (it will drift).
const api = axios.create({
  baseURL: BASE_URL,
  timeout: 15000,
  headers: {
    "Content-Type": "application/json",
  },
});

// ---- Attach the access token to every outgoing request ----
api.interceptors.request.use((config) => {
  const token = localStorage.getItem("access_token");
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
    const isAuthCall = url.includes("/auth/login") || url.includes("/auth/register");

    if (status === 401 && !isAuthCall && !redirecting) {
      redirecting = true;
      ["access_token", "refresh_token", "username", "user_id", "permissions", "groups", "is_superuser"].forEach(
        (key) => localStorage.removeItem(key)
      );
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
