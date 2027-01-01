import { useCallback, useEffect, useRef, useState } from "react";
import { BASE_URL } from "../api/axios";
import api from "../api/axios";
import { getToken } from "../auth/authStore";

// Automatic retries stop after this many failures. The user can press
// Reconnect, and the browser's "online" event starts a fresh round.
export const MAX_RECONNECT_ATTEMPTS = 5;
const RETRY_BASE_MS = 1000;
const RETRY_MAX_MS = 8000;

// Opens one WebSocket for the logged-in user, reconnects with a growing delay
// when it drops, stops after MAX_RECONNECT_ATTEMPTS failures, and hands every
// incoming event to `onMessage`. Returns { status, send, reconnect }.
// status: connecting | open | offline
export function useChatSocket(onMessage) {
  const [status, setStatus] = useState("connecting");
  const socketRef = useRef(null);
  const handlerRef = useRef(onMessage);
  const reconnectRef = useRef(() => {});

  // Always call the latest handler without re-opening the socket.
  useEffect(() => {
    handlerRef.current = onMessage;
  }, [onMessage]);

  useEffect(() => {
    let stopped = false;
    let attempts = 0;
    let timer = null;
    let heartbeat = null;

    const clearTimer = () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
    };

    // The server closes sockets that go 90s without a frame, so keep the
    // connection alive while the user is idle. Cleared with the socket.
    const startHeartbeat = (ws) => {
      clearInterval(heartbeat);
      heartbeat = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "ping" }));
        }
      }, 25000);
    };
    const stopHeartbeat = () => {
      clearInterval(heartbeat);
      heartbeat = null;
    };

    const scheduleRetry = () => {
      if (stopped) return;
      if (attempts >= MAX_RECONNECT_ATTEMPTS) {
        setStatus("offline");
        return;
      }
      const delay = Math.min(RETRY_BASE_MS * 2 ** attempts, RETRY_MAX_MS);
      attempts += 1;
      timer = setTimeout(connect, delay);
    };

    const connect = async () => {
      if (stopped) return;
      clearTimer();
      const token = getToken();
      if (!token) {
        setStatus("offline");
        return;
      }
      setStatus("connecting");

      // Browsers can't send an Authorization header on a WebSocket, so ask the
      // API for a 30-second single-use ticket and put THAT in the URL. The real
      // access token never appears in a URL or in server logs.
      let ticket;
      try {
        const { data } = await api.post("/chat/ws-ticket");
        ticket = data.ticket;
      } catch {
        if (!stopped) scheduleRetry();
        return;
      }
      if (stopped) return;

      // BASE_URL can be absolute (http://api:8000) or same-origin (/api).
      const wsBase = BASE_URL.startsWith("/")
        ? `${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.host}${BASE_URL}`
        : BASE_URL.replace(/^http/, "ws");
      const ws = new WebSocket(`${wsBase}/chat/ws?ticket=${encodeURIComponent(ticket)}`);
      socketRef.current = ws;

      ws.onopen = () => {
        attempts = 0;
        setStatus("open");
        startHeartbeat(ws);
      };

      ws.onmessage = (event) => {
        try {
          handlerRef.current?.(JSON.parse(event.data));
        } catch {
          /* ignore malformed frames */
        }
      };

      ws.onclose = (event) => {
        stopHeartbeat();
        if (socketRef.current === ws) socketRef.current = null;
        if (stopped) return; // intentional close (unmount / StrictMode re-run)
        if (event.code === 4401 || event.code === 4403) {
          // Auth or origin problem: retrying with the same token will not help.
          setStatus("offline");
          return;
        }
        setStatus("connecting");
        scheduleRetry();
      };
    };

    const retryNow = () => {
      if (stopped) return;
      const ws = socketRef.current;
      if (ws && ws.readyState <= WebSocket.OPEN) return; // already open or opening
      clearTimer();
      attempts = 0;
      connect();
    };
    reconnectRef.current = retryNow;

    // Internet came back: give the server a fresh round of retries.
    const onOnline = () => retryNow();
    window.addEventListener("online", onOnline);

    connect();

    return () => {
      stopped = true;
      window.removeEventListener("online", onOnline);
      clearTimer();
      stopHeartbeat();
      socketRef.current?.close();
      socketRef.current = null;
      reconnectRef.current = () => {};
    };
  }, []);

  const send = useCallback((payload) => {
    const ws = socketRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
      return true;
    }
    return false;
  }, []);

  const reconnect = useCallback(() => reconnectRef.current(), []);

  return { status, send, reconnect };
}
