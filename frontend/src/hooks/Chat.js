import api from "./axios";

export const getChatUsers = () => api.get("/chat/users");
export const getConversations = () => api.get("/chat/conversations");
export const openDirectConversations = (userId) =>
  api.post("/chat/conversations/direct", { user_id: userId });

export const getMessages = (
  conversationId,
  { before, after, limit = 30 } = {},
) =>
  api.get(`/chat/conversations/${conversationId}/messages`, {
    params: { before, after, limit },
  });

export const markConversationRead = (conversationId) =>
  api.post(`/chat/conversations/${conversationId}/read`);
