import api from "./axios";

// 👉 Adjust these paths to match your FastAPI router prefixes.
// These match a typical FastAPI + OAuth2PasswordBearer + JWT setup.

// Time to wait before each extra sign-in try. Only transient failures are
// retried: a network error, a timeout or a 5xx from a cold server. A wrong
// password (401) or a rate limit (429) is never retried.
const LOGIN_RETRY_DELAYS_MS = [800, 1800];

function isTransientLoginError(error) {
  if (error.code === "ERR_CANCELED") return false;
  const status = error.response?.status;
  if (status) return status >= 500;
  return true; // no response: offline, timeout or server still starting
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export const loginUser = async (email, password) => {
  // FastAPI's OAuth2PasswordRequestForm expects FORM-ENCODED data,
  // not JSON — this is the #1 gotcha when connecting React to FastAPI auth.
  const postLogin = () => {
    const formData = new URLSearchParams();
    formData.append("username", email.trim());
    formData.append("password", password);
    return api.post("/auth/login", formData, {
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
    });
  };

  for (let attempt = 0; ; attempt += 1) {
    try {
      return await postLogin();
    } catch (error) {
      const canRetry =
        attempt < LOGIN_RETRY_DELAYS_MS.length && isTransientLoginError(error);
      if (!canRetry) throw error;
      await wait(LOGIN_RETRY_DELAYS_MS[attempt]);
    }
  }
};

export const registerUser = (username, email, password) => {
  // Registration endpoints are usually plain JSON in FastAPI (this one
  // isn't part of the OAuth2 spec, so you control the shape).
  return api.post("/auth/register", {
    username: username.trim(),
    email: email.trim().toLowerCase(),
    password,
  });
};

export const requestPasswordReset = (email) => {
  return api.post("/auth/password-reset/request", { email });
};

export const validatePasswordResetToken = (token) => {
  return api.get("/auth/password-reset/validate", { params: { token } });
};

export const confirmPasswordReset = (token, newPassword) => {
  return api.post("/auth/password-reset/confirm", {
    token,
    new_password: newPassword,
  });
};

// Fetches the list of all users. Requires a valid JWT — the axios
// interceptor in ./axios.js attaches it automatically.
// Expected response: an array like
// [{ id: 1, username: "neo", email: "neo@zion.io" }, ...]
export const getAllUsers = () => {
  return api.get("/users/");
};

// Returns the currently logged-in user's own profile: username, email,
// created_at, groups, permissions, is_superuser.
export const getMyProfile = () => {
  return api.get("/users/me")
}



// Deletes a user by ID. Requires delete_users permission (or superuser)
// on the backend — the button is also hidden on the frontend unless
// the current user has that permission, but the backend check is
// what actually enforces it.
// export const deleteUser = (userId) => {
//   return api.delete(`/users/${userId}`);
// };


// List all available groups (for the assign-group functions)
export const getAllGroups= () => {
  return api.get("/users/groups");
}

// Update which groups for a specific user belogs to
export const updateUserGroups= (user_id, groupIds) => {
  return api.put(`/users/${user_id}/groups`, { group_ids: groupIds})
}

export const getUserDetail = (userId) => api.get(`/users/${userId}`);

export const getGroupsDetailed = () => api.get("/users/admin/groups");
export const createGroup = (name, permissionIds) =>
  api.post("/users/admin/groups", { name, permission_ids: permissionIds });
export const deleteGroup = (groupId) => api.delete(`/users/admin/groups/${groupId}`);

export const getAllPermissions = () => api.get("/users/admin/permissions");
export const createPermission = (codename, name, modelName, description) =>
  api.post("/users/admin/permissions", {
    codename,
    name,
    model_name: modelName,
    description,
  });

export const updateUserBasic = (userId, username, email) =>
  api.put(`/users/${userId}`, { username, email });

export const updateUserActiveStatus = (userId, isActive) =>
  api.put(`/users/${userId}/active`, { is_active: isActive });

export const updateUserSuperuserStatus = (userId, isSuperuser) =>
  api.put(`/users/${userId}/superuser`, { is_superuser: isSuperuser });

export const getRegions = () => api.get("/chat/regions");
export const createRegion = (name) => api.post("/chat/regions", { name });
export const getMyVisibility = () => api.get("/chat/me/visibility");
export const updateMyVisibility = (visibility, regionIds) =>
  api.put("/chat/me/visibility", { visibility, region_ids: regionIds });

export const getRegionRequests = () => api.get("/chat/region-requests");
export const createRegionRequest = (name, reason) =>
  api.post("/chat/region-requests", { name, reason: reason || null });
export const approveRegionRequest = (requestId) =>
  api.post(`/chat/region-requests/${requestId}/approve`);
export const rejectRegionRequest = (requestId, note) =>
  api.post(`/chat/region-requests/${requestId}/reject`, { note: note || null });