import { useCallback, useEffect, useRef, useState } from "react";
import { BASE_URL } from "../api/axios";
import api from "../api/axios";

// Opens one WebSocket for the logged-in user, reconnects automatically
// with a growing delay if it drops, and hands every incoming event to
// `onMessage`. Returns { status, send }.
export function useChatSocket(onMessage) {
  const [status, setStatus] = useState("connecting"); // connecting | open | closed
  const socketRef = useRef(null);
  const handlerRef = useRef(onMessage);

  // Always call the latest handler without re-opening the socket.
  useEffect(() => {
    handlerRef.current = onMessage;
  }, [onMessage]);

  useEffect(() => {
    let stopped = false;
    let retry = 0;
    let timer = null;
    let heartbeat = null;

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
      const delay = Math.min(1000 * 2 ** retry, 10000);
      retry += 1;
      timer = setTimeout(connect, delay);
    };

    const connect = async () => {
      if (stopped) return;
      const token = localStorage.getItem("access_token");
      if (!token) {
        setStatus("closed");
        return;
      }

      // Browsers can't send an Authorization header on a WebSocket, so ask the
      // API for a 30-second single-use ticket and put THAT in the URL. The real
      // access token never appears in a URL or in server logs.
      let ticket;
      try {
        const { data } = await api.post("/chat/ws-ticket");
        ticket = data.ticket;
      } catch {
        if (!stopped) {
          setStatus("closed");
          scheduleRetry();
        }
        return;
      }
      if (stopped) return;

      const wsBase = BASE_URL.replace(/^http/, "ws");
      const ws = new WebSocket(`${wsBase}/chat/ws?ticket=${encodeURIComponent(ticket)}`);
      socketRef.current = ws;
      setStatus("connecting");

      ws.onopen = () => {
        retry = 0;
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
        setStatus("closed");
        if (event.code === 4401 || event.code === 4403) return; // auth/origin: retrying won't help
        scheduleRetry();
      };
    };

    connect();

    return () => {
      stopped = true;
      clearTimeout(timer);
      stopHeartbeat();
      socketRef.current?.close();
      socketRef.current = null;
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

  return { status, send };
}
