// In-memory cache for the chat page lists. It lives while the tab stays open,
// belongs to one user, and is only trusted for 30 seconds. A stale list is
// shown at once and refreshed in the background.
const CACHE_TTL_MS = 30 * 1000;

let ownerId = null;
let loadedAt = 0;
let conversations = [];
let people = [];

export function readChatLists(userId) {
  if (!userId || ownerId !== userId || loadedAt === 0) return null;
  return {
    conversations,
    people,
    fresh: Date.now() - loadedAt < CACHE_TTL_MS,
  };
}

export function clearChatLists() {
  ownerId = null;
  loadedAt = 0;
  conversations = [];
  people = [];
}

export function saveChatLists(userId, patch) {
  if (!userId) return;
  if (ownerId !== userId) {
    ownerId = userId;
    loadedAt = 0;
    conversations = [];
    people = [];
  }
  if (patch.conversations !== undefined) conversations = patch.conversations;
  if (patch.people !== undefined) people = patch.people;
  if (patch.fetched) loadedAt = Date.now();
}
