import { useCallback, useEffect, useRef, useState } from "react";
import { notify } from "../lib/notify";
import { useAuth } from "../context/AuthContext";
import { useChatSocket } from "../hooks/useChatSocket";
import {
  getChatUsers,
  getConversations,
  getMessages,
  markConversationRead,
  openDirectConversation,
} from "../api/chat";
import { getErrorMessage } from "../api/errors";
import ConversationList from "../components/chat/ConversationList";
import ChatWindow from "../components/chat/ChatWindow";
import { readChatLists, saveChatLists } from "../components/chat/chatCache";

// How long a loaded thread is trusted before clicking it again re-fetches.
// Without this every conversation click cost a fresh round trip.
const MESSAGE_REFRESH_MS = 30 * 1000;
const READ_RECEIPT_THROTTLE_MS = 5000;
const TYPING_THROTTLE_MS = 2000;
const TYPING_TIMEOUT_MS = 3500;
const SEND_ACK_TIMEOUT_MS = 10000;
const MESSAGE_TTL_MS = 24 * 60 * 60 * 1000;

function emptyThread() {
  return { items: [], hasMore: false, cursor: null, loadingOlder: false };
}

function newClientId() {
  if (typeof crypto !== "undefined" && crypto.randomUUID) return crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function messageKey(m) {
  return typeof m.id === "number" ? `id:${m.id}` : `tmp:${m.client_id}`;
}

function messageSortId(m) {
  return typeof m.id === "number" ? m.id : Number.MAX_SAFE_INTEGER;
}

// Combines two lists of messages without duplications, oldest first.
// Pending (not yet confirmed) messages have a string id and stay at the end.
function mergeMessages(a, b) {
  const byKey = new Map();
  [...a, ...b].forEach((m) => byKey.set(messageKey(m), m));
  return [...byKey.values()].sort(
    (x, y) =>
      messageSortId(x) - messageSortId(y) ||
      new Date(x.sent_at).getTime() - new Date(y.sent_at).getTime()
  );
}

function oldestServerId(items) {
  return items.find((m) => typeof m.id === "number")?.id;
}

function laterOf(a, b) {
  if (!a) return b;
  if (!b) return a;
  return new Date(a).getTime() >= new Date(b).getTime() ? a : b;
}

export default function Chat() {
  const { userId } = useAuth();
  const myId = Number(userId) || 0;

  const cachedLists = readChatLists(myId);
  const [conversations, setConversations] = useState(cachedLists?.conversations ?? []);
  const [people, setPeople] = useState(cachedLists?.people ?? []);
  const [activeId, setActiveId] = useState(null);
  const [messagesByConv, setMessagesByConv] = useState({});
  const [typingByConv, setTypingByConv] = useState({});
  const [loadingList, setLoadingList] = useState(!cachedLists);

  // Refs give the socket handler the *current* values without making it
  // re-create (and re-subscribe) on every render.
  const conversationsRef = useRef([]);
  const activeIdRef = useRef(null);
  const messagesRef = useRef({});
  // conversationId -> timestamp of the last successful fetch
  const loadedAtRef = useRef({});
  // conversationId -> timestamp of the last read receipt we sent
  const lastReadSentRef = useRef({});
  const readTimersRef = useRef({});
  const markReadRef = useRef(null);
  const typingTimersRef = useRef({});
  // client_id -> timeout that marks a message "Not sent" if no answer arrives
  const pendingTimersRef = useRef({});
  const lastTypingSentRef = useRef({});
  useEffect(() => {
    conversationsRef.current = conversations;
  }, [conversations]);
  useEffect(() => {
    activeIdRef.current = activeId;
  }, [activeId]);
  useEffect(() => {
    messagesRef.current = messagesByConv;
  }, [messagesByConv]);

  // Keep the in-memory list cache in step with the state.
  useEffect(() => {
    saveChatLists(myId, { conversations });
  }, [myId, conversations]);
  useEffect(() => {
    saveChatLists(myId, { people });
  }, [myId, people]);

  // Clear timers when leaving the page.
  useEffect(() => {
    const typingTimers = typingTimersRef.current;
    const pendingTimers = pendingTimersRef.current;
    const readTimers = readTimersRef.current;
    return () => {
      Object.values(typingTimers).forEach(clearTimeout);
      Object.values(pendingTimers).forEach(clearTimeout);
      Object.values(readTimers).forEach(clearTimeout);
    };
  }, []);

  const refreshConversations = useCallback(async () => {
    try {
      const res = await getConversations();
      setConversations(res.data);
      saveChatLists(myId, { conversations: res.data, fetched: true });
    } catch {
      /* keep what we have */
    }
  }, [myId]);

  const loadMessages = useCallback(async (conversationId, { force = false } = {}) => {
    const lastLoad = loadedAtRef.current[conversationId];
    if (!force && lastLoad && Date.now() - lastLoad < MESSAGE_REFRESH_MS) {
      return; // already fresh enough: no network round trip
    }
    loadedAtRef.current[conversationId] = Date.now();

    try {
      const res = await getMessages(conversationId);
      const { items, has_more, next_cursor } = res.data;

      setMessagesByConv((prev) => {
        const existing = prev[conversationId];
        if (!existing) {
          return {
            ...prev,
            [conversationId]: { items, hasMore: has_more, cursor: next_cursor, loadingOlder: false },
          };
        }
        // Re-sync (reconnect, reopening a chat): keep older pages the user already loaded.
        const previousOldest = oldestServerId(existing.items);
        const loadedFurtherBack =
          previousOldest !== undefined && previousOldest < (items[0]?.id ?? Infinity);
        return {
          ...prev,
          [conversationId]: {
            items: mergeMessages(existing.items, items),
            hasMore: loadedFurtherBack ? existing.hasMore : has_more,
            cursor: loadedFurtherBack ? existing.cursor : next_cursor,
            loadingOlder: false,
          },
        };
      });
    } catch (error) {
      delete loadedAtRef.current[conversationId]; // allow an immediate retry
      notify.error(getErrorMessage(error, "Failed to load messages"));
      setMessagesByConv((prev) =>
        prev[conversationId] ? prev : { ...prev, [conversationId]: emptyThread() }
      );
    }
  }, []);

  // At most one read receipt per conversation every few seconds. A trailing
  // call is queued so the newest message still gets its receipt.
  const markRead = useCallback((conversationId) => {
    const now = Date.now();
    const wait = READ_RECEIPT_THROTTLE_MS - (now - (lastReadSentRef.current[conversationId] || 0));
    if (wait > 0) {
      if (!readTimersRef.current[conversationId]) {
        readTimersRef.current[conversationId] = setTimeout(() => {
          delete readTimersRef.current[conversationId];
          markReadRef.current?.(conversationId);
        }, wait);
      }
      return;
    }
    lastReadSentRef.current[conversationId] = now;
    markConversationRead(conversationId).catch(() => {
      lastReadSentRef.current[conversationId] = 0; // retry on the next message
    });
  }, []);
  useEffect(() => {
    markReadRef.current = markRead;
  }, [markRead]);

  const failPending = useCallback((clientId) => {
    const timer = pendingTimersRef.current[clientId];
    if (timer) {
      clearTimeout(timer);
      delete pendingTimersRef.current[clientId];
    }
    setMessagesByConv((prev) => {
      let changed = false;
      const next = {};
      for (const [convId, thread] of Object.entries(prev)) {
        if (thread.items.some((m) => m.client_id === clientId && m.pending && !m.failed)) {
          changed = true;
          next[convId] = {
            ...thread,
            items: thread.items.map((m) =>
              m.client_id === clientId && m.pending ? { ...m, failed: true } : m
            ),
          };
        } else {
          next[convId] = thread;
        }
      }
      return changed ? next : prev;
    });
  }, []);

  const clearTyping = useCallback((conversationId) => {
    const timer = typingTimersRef.current[conversationId];
    if (timer) {
      clearTimeout(timer);
      delete typingTimersRef.current[conversationId];
    }
    setTypingByConv((prev) => {
      if (!prev[conversationId]) return prev;
      const next = { ...prev };
      delete next[conversationId];
      return next;
    });
  }, []);

  const markTyping = useCallback(
    (conversationId) => {
      const timer = typingTimersRef.current[conversationId];
      if (timer) clearTimeout(timer);
      typingTimersRef.current[conversationId] = setTimeout(
        () => clearTyping(conversationId),
        TYPING_TIMEOUT_MS
      );
      setTypingByConv((prev) =>
        prev[conversationId] ? prev : { ...prev, [conversationId]: true }
      );
    },
    [clearTyping]
  );

  const loadOlder = useCallback(async (conversationId) => {
    const thread = messagesRef.current[conversationId];
    if (!thread || !thread.hasMore || thread.loadingOlder) return;

    setMessagesByConv((prev) => ({
      ...prev,
      [conversationId]: { ...prev[conversationId], loadingOlder: true },
    }));

    try {
      const res = await getMessages(conversationId, { before: thread.cursor });
      const { items, has_more, next_cursor } = res.data;
      setMessagesByConv((prev) => ({
        ...prev,
        [conversationId]: {
          items: mergeMessages(items, prev[conversationId].items),
          hasMore: has_more,
          cursor: next_cursor,
          loadingOlder: false,
        },
      }));
    } catch (error) {
      notify.error(getErrorMessage(error, "Failed to load older messages"));
      setMessagesByConv((prev) => ({
        ...prev,
        [conversationId]: { ...prev[conversationId], loadingOlder: false },
      }));
    }
  }, []);

  // Initial load. A fresh cached list is used as is; a stale one is shown at
  // once and refreshed in the background.
  useEffect(() => {
    let ignore = false;
    const cached = readChatLists(myId);
    if (cached) {
      // Show the cached list at once, then always refresh in the background so
      // can_send stays correct after a visibility or region change.
      setConversations(cached.conversations);
      setPeople(cached.people);
      setLoadingList(false);
    }

    const load = async () => {
      try {
        const [convRes, peopleRes] = await Promise.all([getConversations(), getChatUsers()]);
        if (ignore) return;
        setConversations(convRes.data);
        setPeople(peopleRes.data);
        saveChatLists(myId, {
          conversations: convRes.data,
          people: peopleRes.data,
          fetched: true,
        });
      } catch (error) {
        if (!ignore) notify.error(getErrorMessage(error, "Failed to load chats"));
      } finally {
        if (!ignore) setLoadingList(false);
      }
    };

    load();
    return () => {
      ignore = true;
    };
  }, [myId]);

  // Refresh the chat list now and then, so a visibility or region change on
  // the other side disables sending without the user having to reload. Also
  // refresh when the tab gets focus again: a socket event can be missed when
  // WebSockets are not available (for example on serverless hosting).
  useEffect(() => {
    const timer = setInterval(() => refreshConversations(), 30000);
    const onFocus = () => refreshConversations();
    const onVisible = () => {
      if (document.visibilityState === "visible") refreshConversations();
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [refreshConversations]);

  // On phones an open conversation goes full-screen (CSS hides the top bar).
  useEffect(() => {
    document.body.classList.toggle("chat-immersive", Boolean(activeId));
    return () => document.body.classList.remove("chat-immersive");
  }, [activeId]);

  // Everything the server pushes to us arrives here.
  const handleSocketMessage = useCallback(
    (event) => {
      if (event.type === "error") {
        if (event.client_id) failPending(event.client_id);
        notify.error("Message not sent", {
          id: "chat-send-error",
          description: event.detail || "Please try again.",
        });
        // Re-fetch the list so can_send reflects a visibility/region mismatch.
        refreshConversations();
        return;
      }
      if (event.type === "typing") {
        if (event.user_id !== myId && typeof event.conversation_id === "number") {
          markTyping(event.conversation_id);
        }
        return;
      }
      if (event.type === "delivered") {
        if (event.user_id === myId) return;
        setConversations((prev) =>
          prev.map((c) =>
            c.id === event.conversation_id && c.other_user.id === event.user_id
              ? { ...c, other_last_delivered_at: laterOf(c.other_last_delivered_at, event.at) }
              : c
          )
        );
        return;
      }
      if (event.type === "read") {
        if (event.user_id === myId) return;
        setConversations((prev) =>
          prev.map((c) =>
            c.id === event.conversation_id && c.other_user.id === event.user_id
              ? {
                  ...c,
                  other_last_read_at: laterOf(c.other_last_read_at, event.at),
                  other_last_delivered_at: laterOf(c.other_last_delivered_at, event.at),
                }
              : c
          )
        );
        return;
      }
      if (event.type === "visibility_changed") {
        // Someone in a chat changed visibility or regions: refresh can_send
        // so the match notice and the send button update at once.
        refreshConversations();
        return;
      }
      if (event.type !== "message") return;

      const msg = event.message;
      const convId = msg.conversation_id;
      const clientId = event.client_id;

      if (clientId) {
        const timer = pendingTimersRef.current[clientId];
        if (timer) {
          clearTimeout(timer);
          delete pendingTimersRef.current[clientId];
        }
      }
      if (msg.sender_id !== myId) clearTyping(convId);

      // Add to the open message list. The pending copy is replaced by the
      // saved message that carries the real id and server timestamp.
      setMessagesByConv((prev) => {
        const thread = prev[convId];
        if (!thread && activeIdRef.current !== convId) return prev;
        const base = thread || emptyThread();
        let items = base.items;
        if (clientId) {
          items = items.filter((m) => m.client_id !== clientId);
        }
        if (items.some((m) => m.id === msg.id)) {
          return items === base.items ? prev : { ...prev, [convId]: { ...base, items } };
        }
        return { ...prev, [convId]: { ...base, items: [...items, msg] } };
      });

      // Someone started a brand-new chat with us: fetch it.
      if (!conversationsRef.current.some((c) => c.id === convId)) {
        refreshConversations();
        return;
      }

      const isActive = activeIdRef.current === convId;
      const fromMe = msg.sender_id === myId;

      // Move this conversation to the top with the new preview.
      setConversations((prev) => {
        const target = prev.find((c) => c.id === convId);
        if (!target) return prev;
        const updated = {
          ...target,
          last_message: msg,
          unread_count: isActive || fromMe ? 0 : target.unread_count + 1,
        };
        return [updated, ...prev.filter((c) => c.id !== convId)];
      });

      if (isActive && !fromMe) markRead(convId);
    },
    [myId, markRead, markTyping, clearTyping, failPending, refreshConversations]
  );

  const { status, send, reconnect } = useChatSocket(handleSocketMessage);

  // If the connection dropped and came back, we may have missed messages: re-sync.
  const hadConnection = useRef(false);
  useEffect(() => {
    if (status !== "open") return;
    if (hadConnection.current) {
      refreshConversations();
      // Reconnected: we may have missed messages, so bypass the freshness cache.
      if (activeIdRef.current) {
        loadMessages(activeIdRef.current, { force: true });
        markRead(activeIdRef.current); // messages loaded now are on screen
      }
    }
    hadConnection.current = true;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status]);

  const selectConversation = useCallback(
    (id) => {
      setActiveId(id);

      const conv = conversationsRef.current.find((c) => c.id === id);
      if (conv && conv.unread_count > 0) {
        setConversations((prev) =>
          prev.map((c) => (c.id === id ? { ...c, unread_count: 0 } : c))
        );
        markRead(id);
      }

      loadMessages(id);
      // Re-check the match state for the open chat at once, even when the
      // socket is down: this shows the block warning before the user types.
      refreshConversations();
    },
    [loadMessages, markRead, refreshConversations]
  );

  const startChat = useCallback(
    async (person) => {
      const existing = conversationsRef.current.find((c) => c.other_user.id === person.id);
      if (existing) {
        selectConversation(existing.id);
        return;
      }
      try {
        const res = await openDirectConversation(person.id);
        setConversations((prev) =>
          prev.some((c) => c.id === res.data.id) ? prev : [res.data, ...prev]
        );
        selectConversation(res.data.id);
      } catch (error) {
        notify.error(getErrorMessage(error, "Could not start chat"));
      }
    },
    [selectConversation]
  );

  const handleSend = useCallback(
    (content) => {
      const convId = activeIdRef.current;
      if (!convId) return false;
      const clientId = newClientId();
      const pending = {
        id: `pending-${clientId}`,
        client_id: clientId,
        conversation_id: convId,
        sender_id: myId,
        content,
        sent_at: new Date().toISOString(),
        expires_at: new Date(Date.now() + MESSAGE_TTL_MS).toISOString(),
        pending: true,
        failed: false,
      };

      if (!send({ type: "message", conversation_id: convId, content, client_id: clientId })) {
        notify.error("Not connected. Reconnect before sending.");
        return false;
      }

      // Show the message at once, with the sender's time and a clock icon.
      setMessagesByConv((prev) => {
        const thread = prev[convId] || emptyThread();
        return { ...prev, [convId]: { ...thread, items: [...thread.items, pending] } };
      });
      setConversations((prev) => {
        const target = prev.find((c) => c.id === convId);
        if (!target) return prev;
        const updated = { ...target, last_message: pending };
        return [updated, ...prev.filter((c) => c.id !== convId)];
      });

      pendingTimersRef.current[clientId] = setTimeout(
        () => failPending(clientId),
        SEND_ACK_TIMEOUT_MS
      );
      return true;
    },
    [failPending, myId, send]
  );

  const handleTyping = useCallback(() => {
    const convId = activeIdRef.current;
    if (!convId) return;
    const now = Date.now();
    if (now - (lastTypingSentRef.current[convId] || 0) < TYPING_THROTTLE_MS) return;
    if (send({ type: "typing", conversation_id: convId })) {
      lastTypingSentRef.current[convId] = now;
    }
  }, [send]);

  const activeConversation = conversations.find((c) => c.id === activeId) || null;
  const activeThread = activeId ? messagesByConv[activeId] : null;

  // Show one warning notification whenever the open chat cannot send, and
  // dismiss it as soon as the settings match again or another chat opens.
  const blockedNoticeRef = useRef("");
  useEffect(() => {
    if (activeConversation?.can_send === false) {
      const reason =
        activeConversation.send_block_reason ||
        `You and ${activeConversation.other_user.username} must match visibility and region settings to send messages.`;
      const key = `${activeConversation.id}:${reason}`;
      if (blockedNoticeRef.current !== key) {
        blockedNoticeRef.current = key;
        notify.warning("Sending is blocked", {
          id: "chat-blocked",
          description: reason,
          duration: 6000,
        });
      }
      return;
    }
    blockedNoticeRef.current = "";
    notify.dismiss("chat-blocked");
  }, [activeConversation]);

  return (
    <div className={`chat-shell ${activeId ? "chat-shell-open" : ""}`}>
      <ConversationList
        conversations={conversations}
        people={people}
        activeId={activeId}
        status={status}
        typingByConv={typingByConv}
        loading={loadingList}
        onSelect={selectConversation}
        onStartChat={startChat}
        onReconnect={reconnect}
      />
      <ChatWindow
        conversation={activeConversation}
        messages={activeThread ? activeThread.items : []}
        loading={activeId ? !activeThread : false}
        hasMore={activeThread?.hasMore ?? false}
        loadingOlder={activeThread?.loadingOlder ?? false}
        onLoadOlder={() => loadOlder(activeId)}
        myId={myId}
        canSend={status === "open" && activeConversation?.can_send !== false}
        status={status}
        typing={Boolean(activeId && typingByConv[activeId])}
        otherLastReadAt={activeConversation?.other_last_read_at}
        otherLastDeliveredAt={activeConversation?.other_last_delivered_at}
        onSend={handleSend}
        onTyping={handleTyping}
        onBack={() => setActiveId(null)}
      />
    </div>
  );
}
