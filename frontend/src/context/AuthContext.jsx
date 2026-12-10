import { createContext, useContext, useState, useEffect } from "react";


// Decodes a JWT's payload without needing any library.
// Returns null if the token is malformed.
function decodeJwt(token) {
  try {
    return JSON.parse(atob(token.split(".")[1]));
  } catch {
    return null;
  }
}

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  // On first load, check localStorage to see if a token already exists
  // (this is what keeps the user "logged in" after a page refresh)
  const [accessToken, setAccessToken] = useState(
    localStorage.getItem("access_token")
  );
  const [username, setUsername] = useState(
    localStorage.getItem("username") || ""
  );

  const [ permissions, setPermissions ] = useState(
    JSON.parse(localStorage.getItem("permissions") || "[]")
  )

  const [ groups,setGroups ] = useState(
    JSON.parse(localStorage.getItem("groups") || "[]")
  )

  const [userId, setUserId] = useState(
    localStorage.getItem("user_id") || null
  );

  const [isSuperuser, setIsSuperuser] = useState(
    localStorage.getItem("is_superuser") === "true"
  );


  const isAuthenticated = !!accessToken;

  // Called after a successful login
  const login = ({ access, refresh, username: uname, permissions: perms, groups: grps, user_id, is_superuser }) => {
    localStorage.setItem("access_token", access);
    if (refresh) localStorage.setItem("refresh_token", refresh);
    if (uname) localStorage.setItem("username", uname);
    if (user_id) localStorage.setItem("user_id", user_id);
    localStorage.setItem("permissions", JSON.stringify(perms || []));
    localStorage.setItem("groups", JSON.stringify(grps || []));
    localStorage.setItem("is_superuser", String(!!is_superuser));

    setAccessToken(access);
    setUsername(uname || "");
    setUserId(user_id || null);
    setPermissions(perms || []);
    setGroups(grps || []);
    setIsSuperuser(!!is_superuser);
  }

  // Called on logout, or when the token expires
  const logout = () => {
    // Clear EVERY key the app writes, including user_id (it used to survive
    // logout, so the next person on the device inherited the previous id).
    [
      "access_token",
      "refresh_token",
      "username",
      "user_id",
      "permissions",
      "groups",
      "is_superuser",
    ].forEach((key) => localStorage.removeItem(key));
    setAccessToken(null);
    setUsername("");
    setUserId(null);
    setPermissions([]);
    setGroups([]);
    setIsSuperuser(false);
  };

  // Re-fetches the current user's permissions/groups from the backend
  // without needing to log in again. Call this after an admin changes
  // someone's groups, or periodically, to keep permissions fresh.
  const refreshPermissions = async () => {
    if (!accessToken) return;
    try {
      // Dynamic import avoids a circular import between AuthContext and api/auth.js
      const { getMyProfile } = await import("../api/auth");
      const response = await getMyProfile();
      const perms = response.data.permissions || [];
      const grps = response.data.groups || [];
      const superuser = !!response.data.is_superuser;

      localStorage.setItem("permissions", JSON.stringify(perms));
      localStorage.setItem("groups", JSON.stringify(grps));
      localStorage.setItem("is_superuser", String(superuser));
      // /users/me returns `id` (not `user_id`); using the wrong key meant the
      // stored user id never refreshed (and Chat could not identify "my"
      // messages after a permissions refresh).
      if (response.data.id != null) {
        localStorage.setItem("user_id", String(response.data.id));
        setUserId(String(response.data.id));
      }
      setPermissions(perms);
      setGroups(grps);
      setIsSuperuser(superuser);
    } catch {
      // Silently ignore — if this fails, the user just keeps their
      // last-known permissions until the next successful refresh.
    }
  };
    
  const hasPermission = (codeName) => permissions.includes(codeName);
  const hasGroup = (groupName) => groups.includes(groupName);

  // Keep multiple tabs in sync (optional nice-to-have)
  useEffect(() => {
    const syncLogout = (e) => {
      if (e.key === "access_token" && !e.newValue) {
        setAccessToken(null);
        setUsername("");
        setUserId(null);
        setPermissions([]);
        setGroups([]);
        setIsSuperuser(false);
      }
    };
    window.addEventListener("storage", syncLogout);
    return () => window.removeEventListener("storage", syncLogout);
  }, []);
  useEffect(() => {
    if (!accessToken) return;

    // If the token is already expired (e.g. stale localStorage), log out now.
    // This is done BEFORE registering listeners so nothing leaks on early exit.
    const payload = decodeJwt(accessToken);
    if (!payload?.exp) {
      logout();
      return;
    }
    const msUntilExpiry = payload.exp * 1000 - Date.now();
    if (msUntilExpiry <= 0) {
      logout();
      return;
    }

    const onFocus = () => refreshPermissions();
    window.addEventListener("focus", onFocus);
    const interval = setInterval(refreshPermissions, 2 * 60 * 1000);
    const timer = setTimeout(logout, msUntilExpiry);

    return () => {
      window.removeEventListener("focus", onFocus);
      clearInterval(interval);
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accessToken]);

  return (
    <AuthContext.Provider
      value={{
        accessToken,
        username,
        userId,
        permissions,
        groups,
        isSuperuser,
        isAuthenticated,
        login,
        logout,
        hasPermission,
        hasGroup,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
