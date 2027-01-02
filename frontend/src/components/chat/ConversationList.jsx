import { useState } from "react";
import { Link } from "react-router-dom";
import { AlertCircle, MessageCircle, Search, Settings2, Users } from "lucide-react";
import Avatar from "./Avatar";
import { formatTime, truncate } from "./chatUtils";
import { PageLoader } from "../AppLoader";
import InfoTip from "../InfoTip";

const STATUS_LABEL = {
  open: "Connected",
  connecting: "Connecting...",
  offline: "Offline",
};

export default function ConversationList({
  conversations,
  people,
  activeId,
  status,
  typingByConv,
  loading,
  onSelect,
  onStartChat,
  onReconnect,
}) {
  const [tab, setTab] = useState("chats");
  const [query, setQuery] = useState("");

  const q = query.trim().toLowerCase();
  const filteredChats = conversations.filter((c) =>
    c.other_user.username.toLowerCase().includes(q)
  );
  const filteredPeople = people.filter((p) => p.username.toLowerCase().includes(q));
  const totalUnread = conversations.reduce((sum, c) => sum + c.unread_count, 0);

  return (
    <div className="chat-list">
      <div className="chat-list-header">
        <div className="chat-list-title">
          Messages
          <InfoTip
            title="About chat"
            text="Chats lists your conversations. People lists members you can start a chat with."
            sections={[
              ["Real-time:", "Messages arrive at once when the green dot shows a live connection."],
              ["24 hours:", "Every message is deleted 24 hours after it is sent."],
              ["Sending rule:", "You and the other person must match visibility and region settings to send. You can always read old messages."],
              ["Receipts:", "One tick means sent. Two ticks mean received or seen."],
            ]}
          />
          <span
            className={`chat-conn chat-conn-${status}`}
            title={STATUS_LABEL[status]}
          />
          {status === "offline" && (
            <button type="button" className="chat-reconnect-btn" onClick={onReconnect}>
              Reconnect
            </button>
          )}
        </div>
        <Link to="/chat/visibility" className="chat-icon-link" title="Who can see me">
          <Settings2 size={18} />
        </Link>
      </div>

      <div className="chat-tabs">
        <button
          type="button"
          className={`chat-tab ${tab === "chats" ? "chat-tab-active" : ""}`}
          onClick={() => setTab("chats")}
        >
          <MessageCircle size={15} />
          Chats
          {totalUnread > 0 && <span className="chat-badge">{totalUnread}</span>}
        </button>
        <button
          type="button"
          className={`chat-tab ${tab === "people" ? "chat-tab-active" : ""}`}
          onClick={() => setTab("people")}
        >
          <Users size={15} />
          People
        </button>
      </div>

      <div className="chat-search">
        <Search size={15} />
        <input
          type="text"
          placeholder={tab === "chats" ? "Search chats" : "Search people"}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>

      <div className="chat-items">
        {loading ? (
          <PageLoader compact label="Loading chats..." />
        ) : tab === "chats" ? (
          filteredChats.length === 0 ? (
            <div className="chat-empty-list">
              {conversations.length === 0
                ? "No conversations yet. Open the People tab to start one."
                : "No chats match your search."}
            </div>
          ) : (
            filteredChats.map((c) => {
              // A message can expire while the page is open, so hide stale previews.
              const last =
                c.last_message && new Date(c.last_message.expires_at) > new Date()
                  ? c.last_message
                  : null;

              // In a 1-on-1 chat, a message is mine if the other person didn't send it.
              const lastIsMine = last && last.sender_id !== c.other_user.id;
              const isTyping = Boolean(typingByConv?.[c.id]);
              const preview = isTyping
                ? "typing..."
                : last
                  ? `${lastIsMine ? "You: " : ""}${truncate(last.content, 34)}`
                  : "No recent messages";

              return (
                <button
                  key={c.id}
                  type="button"
                  className={`chat-item ${activeId === c.id ? "chat-item-active" : ""} ${
                    c.unread_count > 0 ? "chat-item-unread" : ""
                  }`}
                  onClick={() => onSelect(c.id)}
                >
                  <Avatar name={c.other_user.username} />
                  <div className="chat-item-body">
                    <div className="chat-item-top">
                      <span className="chat-item-name">{c.other_user.username}</span>
                      {c.can_send === false && (
                        <span
                          className="chat-item-blocked"
                          title={c.send_block_reason || "Sending is blocked"}
                          aria-label="Sending is blocked"
                        >
                          <AlertCircle size={13} />
                        </span>
                      )}
                      {last && (
                        <span
                          className={`chat-item-time ${
                            c.unread_count > 0 ? "chat-item-time-unread" : ""
                          }`}
                        >
                          {formatTime(last.sent_at)}
                        </span>
                      )}
                    </div>
                    <div className="chat-item-bottom">
                      <span
                        className={`chat-item-preview ${
                          isTyping ? "chat-item-preview-typing" : ""
                        }`}
                      >
                        {preview}
                      </span>
                      {c.unread_count > 0 && <span className="chat-badge">{c.unread_count}</span>}
                    </div>
                  </div>
                </button>
              );
            })
          )
        ) : filteredPeople.length === 0 ? (
          <div className="chat-empty-list">
            {people.length === 0
              ? "Nobody is visible to you yet. People show up here when they are visible to everyone, or share a region with you."
              : "No one matches your search."}
          </div>
        ) : (
          filteredPeople.map((p) => (
            <button
              key={p.id}
              type="button"
              className="chat-item"
              onClick={() => {
                onStartChat(p);
                setTab("chats");
              }}
            >
              <Avatar name={p.username} />
              <div className="chat-item-body">
                <div className="chat-item-name">{p.username}</div>
                <div className="chat-item-preview">Tap to start chatting</div>
              </div>
            </button>
          ))
        )}
      </div>
    </div>
  );
}