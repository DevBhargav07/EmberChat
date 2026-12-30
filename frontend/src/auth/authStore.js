// Central in-memory auth store.
//
// Permissions, groups and user identity live only in memory. They are fetched
// fresh from /users/me on page load and refreshed after a short TTL, so a user
// cannot edit permissions in browser storage to unlock hidden UI.
//
// Only the access token is persisted, and only in sessionStorage (gone when
// the tab closes). Old localStorage copies are removed on startup.

const SESSION_KEY = "access_token";
const LEGACY_KEYS = [
  "access_token",
  "refresh_token",
  "username",
  "user_id",
  "permissions",
  "groups",
  "is_superuser",
];

// Cached profile (permissions/groups) is trusted for this long.
export const PROFILE_TTL_MS = 60 * 1000;

function emptyProfile() {
  return {
    userId: null,
    username: "",
    permissions: [],
    groups: [],
    isSuperuser: false,
  };
}

let token = null;
let profile = emptyProfile();
let profileFetchedAt = 0;

function safeSessionGet() {
  try {
    return sessionStorage.getItem(SESSION_KEY);
  } catch {
    return null;
  }
}

function safeSessionSet(value) {
  try {
    if (value) sessionStorage.setItem(SESSION_KEY, value);
    else sessionStorage.removeItem(SESSION_KEY);
  } catch {
    /* storage blocked: token still works in memory for this page */
  }
}

function removeLegacyStorage() {
  try {
    LEGACY_KEYS.forEach((key) => localStorage.removeItem(key));
  } catch {
    /* storage blocked */
  }
}

// Runs once when this module is first imported, before any request is made.
function hydrate() {
  let stored = safeSessionGet();
  let legacy = null;
  try {
    legacy = localStorage.getItem("access_token");
  } catch {
    legacy = null;
  }
  if (!stored && legacy) {
    stored = legacy;
    safeSessionSet(stored);
  }
  removeLegacyStorage();
  token = stored || null;
}

hydrate();

function cleanStringList(value) {
  if (!Array.isArray(value)) return [];
  return value.filter((item) => typeof item === "string");
}

export function getToken() {
  return token;
}

export function setToken(nextToken) {
  token = nextToken ? String(nextToken) : null;
  safeSessionSet(token);
}

export function getProfile() {
  return profile;
}

export function isProfileFresh() {
  return profileFetchedAt > 0 && Date.now() - profileFetchedAt < PROFILE_TTL_MS;
}

export function setProfile(data) {
  const raw = data || {};
  const id = raw.id ?? raw.user_id ?? null;
  profile = {
    userId: id != null ? String(id) : null,
    username: typeof raw.username === "string" ? raw.username : "",
    permissions: cleanStringList(raw.permissions),
    groups: cleanStringList(raw.groups),
    isSuperuser: raw.is_superuser === true,
  };
  profileFetchedAt = Date.now();
  return profile;
}

export function clearAuth() {
  token = null;
  profile = emptyProfile();
  profileFetchedAt = 0;
  safeSessionSet(null);
  removeLegacyStorage();
}

// Decodes a JWT payload without a library. Returns null if malformed.
export function decodeJwt(jwtToken) {
  try {
    const part = jwtToken.split(".")[1];
    if (!part) return null;
    const base64 = part.replace(/-/g, "+").replace(/_/g, "/");
    return JSON.parse(atob(base64));
  } catch {
    return null;
  }
}
