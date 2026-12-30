import { createContext, useContext, useState, useEffect, useCallback } from "react";
import {
  decodeJwt,
  getToken,
  getProfile,
  setToken,
  setProfile as storeProfile,
  isProfileFresh,
  clearAuth,
} from "../auth/authStore";

const AuthContext = createContext(null);

const initialProfile = getProfile();

export function AuthProvider({ children }) {
  const [accessToken, setAccessToken] = useState(() => getToken());
  const [username, setUsername] = useState(initialProfile.username);
  const [permissions, setPermissions] = useState(initialProfile.permissions);
  const [groups, setGroups] = useState(initialProfile.groups);
  const [userId, setUserId] = useState(initialProfile.userId);
  const [isSuperuser, setIsSuperuser] = useState(initialProfile.isSuperuser);
  // True while the saved session is checked against /users/me on page load.
  const [initializing, setInitializing] = useState(() => Boolean(getToken()));

  const applyProfile = useCallback((data) => {
    const next = storeProfile(data);
    setUsername(next.username);
    setUserId(next.userId);
    setPermissions(next.permissions);
    setGroups(next.groups);
    setIsSuperuser(next.isSuperuser);
    return next;
  }, []);

  const logout = useCallback(() => {
    clearAuth();
    setAccessToken(null);
    setUsername("");
    setUserId(null);
    setPermissions([]);
    setGroups([]);
    setIsSuperuser(false);
    setInitializing(false);
  }, []);

  // Fetches fresh permissions/groups from the backend. Skipped when the
  // cached profile is still fresh, unless `force` is true.
  const refreshPermissions = useCallback(
    async ({ force = false } = {}) => {
      if (!getToken()) return;
      if (!force && isProfileFresh()) return;
      try {
        // Dynamic import avoids a circular import between AuthContext and api/auth.
        const { getMyProfile } = await import("../api/auth");
        const response = await getMyProfile();
        applyProfile(response.data);
      } catch {
        // Keep the last-loaded profile until the next successful refresh.
        // A 401 is handled by the axios interceptor, which clears the session.
      }
    },
    [applyProfile]
  );

  // Called after a successful login.
  const login = useCallback(
    ({ access, username: uname, permissions: perms, groups: grps, user_id, is_superuser }) => {
      setToken(access);
      setAccessToken(access);
      applyProfile({
        id: user_id,
        username: uname,
        permissions: perms,
        groups: grps,
        is_superuser,
      });
      setInitializing(false);
    },
    [applyProfile]
  );

  const hasPermission = useCallback(
    (codeName) => permissions.includes(codeName),
    [permissions]
  );
  const hasGroup = useCallback((groupName) => groups.includes(groupName), [groups]);

  // On page load (or after login): verify the token, then load the profile
  // from the server instead of trusting anything saved in the browser.
  useEffect(() => {
    if (!accessToken) return undefined;

    const payload = decodeJwt(accessToken);
    if (!payload?.exp) {
      logout();
      return undefined;
    }
    const msUntilExpiry = payload.exp * 1000 - Date.now();
    if (msUntilExpiry <= 0) {
      logout();
      return undefined;
    }

    let cancelled = false;

    const loadProfile = async () => {
      if (isProfileFresh()) {
        setInitializing(false);
        return;
      }
      setInitializing(true);
      try {
        const { getMyProfile } = await import("../api/auth");
        const response = await getMyProfile();
        if (!cancelled) applyProfile(response.data);
      } catch {
        if (!cancelled) logout();
      } finally {
        if (!cancelled) setInitializing(false);
      }
    };
    loadProfile();

    const onFocus = () => refreshPermissions();
    window.addEventListener("focus", onFocus);
    const interval = setInterval(() => refreshPermissions({ force: true }), 2 * 60 * 1000);
    const timer = setTimeout(logout, msUntilExpiry);

    return () => {
      cancelled = true;
      window.removeEventListener("focus", onFocus);
      clearInterval(interval);
      clearTimeout(timer);
    };
  }, [accessToken, applyProfile, logout, refreshPermissions]);

  return (
    <AuthContext.Provider
      value={{
        accessToken,
        username,
        userId,
        permissions,
        groups,
        isSuperuser,
        isAuthenticated: !!accessToken,
        initializing,
        login,
        logout,
        refreshPermissions,
        hasPermission,
        hasGroup,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
