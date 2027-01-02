import { useEffect, useState } from "react";
import { useParams, useNavigate } from "react-router-dom";
import { notify } from "../lib/notify";
import { ArrowLeft, Pencil, X, Check, ShieldCheck } from "lucide-react";
import {
  getUserDetail,
  getAllGroups,
  updateUserGroups,
  updateUserBasic,
  updateUserActiveStatus,
  updateUserSuperuserStatus,
} from "../api/auth";
import { FormatDate } from "../components/FormatDate";
import GroupBadge from "../components/GroupBadge";
import { useAuth } from "../context/AuthContext";
import ConfirmDialog from "../components/ConfirmDialog";
import InfoTip from "../components/InfoTip";
import { PageLoader, ButtonLoader } from "../components/AppLoader";
export default function UserDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { userId: myUserId, hasPermission, isSuperuser } = useAuth();

  const [user, setUser] = useState(null);
  const [allGroups, setAllGroups] = useState([]);
  const [selectedGroupIds, setSelectedGroupIds] = useState([]);
  const [loading, setLoading] = useState(true);
  const [savingGroups, setSavingGroups] = useState(false);

  const [editingBasic, setEditingBasic] = useState(false);
  const [basicForm, setBasicForm] = useState({ username: "", email: "" });
  const [savingBasic, setSavingBasic] = useState(false);

  const [savingActive, setSavingActive] = useState(false);
  const [savingSuperuser, setSavingSuperuser] = useState(false);
  const [confirmAction, setConfirmAction] = useState(null);

  // Read the flag from AuthContext (single source of truth after login and
  // after refreshPermissions), not straight out of localStorage.
  const canManageGroups = hasPermission("change_users");
  const canEditBasic = hasPermission("change_users");
  const isOwnPage = String(myUserId) === String(id);

  // Shared fetch logic, used both by the auto-load effect (with an
  // ignore guard) and by manual re-fetches after a save (no guard
  // needed there, since it's a one-off user-triggered action).
  const fetchUserData = async () => {
    const [userRes, groupsRes] = await Promise.all([
      getUserDetail(id),
      canManageGroups ? getAllGroups() : Promise.resolve({ data: [] }),
    ]);
    return { userRes, groupsRes };
  };

  const applyUserData = ({ userRes, groupsRes }) => {
    setUser(userRes.data);
    setBasicForm({ username: userRes.data.username, email: userRes.data.email });
    setAllGroups(groupsRes.data);
    setSelectedGroupIds(
      groupsRes.data.filter((g) => userRes.data.groups.includes(g.name)).map((g) => g.id)
    );
  };

  // Manual re-fetch, used after saves. No ignore-guard needed since
  // it's triggered once per user action, not by an effect that can
  // double-fire.
  const reload = async () => {
    try {
      const result = await fetchUserData();
      applyUserData(result);
    } catch (error) {
      notify.error(error.response?.data?.detail || "Failed to load user");
    }
  };

  useEffect(() => {
    let ignore = false;

    const load = async () => {
      try {
        const result = await fetchUserData();
        if (!ignore) {
          applyUserData(result);
        }
      } catch (error) {
        if (!ignore) {
          notify.error(error.response?.data?.detail || "Failed to load user");
        }
      } finally {
        if (!ignore) {
          setLoading(false);
        }
      }
    };

    load();

    return () => {
      ignore = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  const toggleGroup = (groupId) => {
    setSelectedGroupIds((prev) =>
      prev.includes(groupId) ? prev.filter((gid) => gid !== groupId) : [...prev, groupId]
    );
  };

  const handleSaveGroups = async () => {
    setSavingGroups(true);
    try {
      await updateUserGroups(user.id, selectedGroupIds);
      notify.success("Groups updated");
      reload();
    } catch (error) {
      notify.error(error.response?.data?.detail || "Failed to update groups");
    } finally {
      setSavingGroups(false);
    }
  };

  const handleSaveBasic = async () => {
    setSavingBasic(true);
    try {
      await updateUserBasic(user.id, basicForm.username, basicForm.email);
      notify.success("User details updated");
      setEditingBasic(false);
      reload();
    } catch (error) {
      notify.error(error.response?.data?.detail || "Failed to update user");
    } finally {
      setSavingBasic(false);
    }
  };

  const runConfirmAction = async () => {
    if (!confirmAction) return;
    await confirmAction.run();
  };

  const handleToggleActive = async () => {
    const next = !user.is_active;
    const label = next ? "activate" : "deactivate";
    setConfirmAction({
      title: next ? "Activate user" : "Deactivate user",
      message: `Are you sure you want to ${label} ${user.username}?`,
      confirmLabel: next ? "Activate" : "Deactivate",
      tone: next ? "success" : "danger",
      busy: savingActive,
      run: async () => {
        setSavingActive(true);
        try {
          await updateUserActiveStatus(user.id, next);
          notify.success(`User ${next ? "activated" : "deactivated"}`);
          setConfirmAction(null);
          reload();
        } catch (error) {
          notify.error(error.response?.data?.detail || "Failed to update status");
        } finally {
          setSavingActive(false);
        }
      },
    });
  };

  const handleToggleSuperuser = async () => {
    const next = !user.is_superuser;
    const label = next ? "grant superuser to" : "revoke superuser from";
    setConfirmAction({
      title: next ? "Grant superuser" : "Revoke superuser",
      message: `Are you sure you want to ${label} ${user.username}?`,
      confirmLabel: next ? "Grant" : "Revoke",
      tone: next ? "success" : "danger",
      busy: savingSuperuser,
      run: async () => {
        setSavingSuperuser(true);
        try {
          await updateUserSuperuserStatus(user.id, next);
          notify.success(`Superuser status ${next ? "granted" : "revoked"}`);
          setConfirmAction(null);
          reload();
        } catch (error) {
          notify.error(error.response?.data?.detail || "Failed to update superuser status");
        } finally {
          setSavingSuperuser(false);
        }
      },
    });
  };

  if (loading) return (
    <div className="page-content">
      <PageLoader label="Loading user..." />
    </div>
  );
  if (!user) return <div className="page-content">User not found.</div>;

  return (
    <div className="page-content profile-page">
      <button className="back-link" onClick={() => navigate(-1)}>
        <ArrowLeft size={16} />
        <span>Back</span>
      </button>

      {/* Avatar header */}
      <div className="profile-avatar-header">
        <div className="profile-avatar-circle">
          {(isOwnPage ? "Me" : user.username)?.slice(0, 2).toUpperCase()}
        </div>
        <div className="profile-avatar-info">
          <h1>{isOwnPage ? "My Profile" : user.username}</h1>
          <span className="profile-role-pill">
            {user.is_superuser ? "Superuser" : "Member"}
          </span>
        </div>
      </div>

      <div className="profile-section">
        <div className="profile-section-header">
          <h2>Details</h2>
          {canEditBasic && !editingBasic && (
            <button className="icon-btn" title="Edit details" onClick={() => setEditingBasic(true)}>
              <Pencil size={15} />
            </button>
          )}
        </div>

        {!editingBasic ? (
          <>
            <div className="profile-row">
              <span className="profile-label">Username</span>
              <span className="profile-value">{user.username}</span>
            </div>
            <div className="profile-row">
              <span className="profile-label">Email</span>
              <span className="profile-value">{user.email}</span>
            </div>
          </>
        ) : (
          <div className="profile-edit-form">
            <input
              type="text"
              className="admin-input"
              value={basicForm.username}
              onChange={(e) => setBasicForm({ ...basicForm, username: e.target.value })}
              placeholder="Username"
            />
            <input
              type="email"
              className="admin-input"
              value={basicForm.email}
              onChange={(e) => setBasicForm({ ...basicForm, email: e.target.value })}
              placeholder="Email"
            />
            <div className="profile-edit-actions">
              <button type="button" className="modal-btn-primary" onClick={handleSaveBasic} disabled={savingBasic}>
                {savingBasic ? <ButtonLoader /> : <Check size={15} />}
                {savingBasic ? "Saving..." : "Save"}
              </button>
              <button
                className="modal-btn-secondary"
                onClick={() => {
                  setEditingBasic(false);
                  setBasicForm({ username: user.username, email: user.email });
                }}
              >
                <X size={15} />
                Cancel
              </button>
            </div>
          </div>
        )}

        <div className="profile-row">
          <span className="profile-label">Account created</span>
          <span className="profile-value">
            <FormatDate timestamp={user.created_at} />
          </span>
        </div>
        <div className="profile-row">
          <span className="profile-label">Role</span>
          <span className="profile-value">
            {user.is_superuser ? "Superuser" : "Standard user"}
            {isSuperuser && !isOwnPage && (
              <button
                className="status-toggle-link"
                onClick={handleToggleSuperuser}
                disabled={savingSuperuser}
              >
                {user.is_superuser ? "Revoke" : "Grant"}
              </button>
            )}
          </span>
        </div>
        <div className="profile-row">
          <span className="profile-label">Status</span>
          <span className="profile-value">
            {user.is_active ? "Active" : "Inactive"}
            {isSuperuser && !isOwnPage && (
              <button
                className="status-toggle-link"
                onClick={handleToggleActive}
                disabled={savingActive}
              >
                {user.is_active ? "Deactivate" : "Activate"}
              </button>
            )}
          </span>
        </div>
      </div>

      <div className="profile-section">
        <div className="title-with-info">
          <h2>Groups</h2>
          <InfoTip
            title="User groups"
            text={canManageGroups
              ? "Select the groups for this user, then click Save groups. Each group gives its permissions at once."
              : "These are the groups of this member. You need the change_users permission to edit them."}
          />
        </div>
        {!canManageGroups ? (
          user.groups.length === 0 ? (
            <p className="profile-empty">No groups assigned.</p>
          ) : (
            <div className="profile-tags">
              {user.groups.map((g) => (
                <GroupBadge key={g} name={g} variant="pill" />
              ))}
            </div>
          )
        ) : (
          <>
            <div className="modal-group-list">
              {allGroups.map((g) => (
                <label key={g.id} className="modal-group-item">
                  <input
                    type="checkbox"
                    checked={selectedGroupIds.includes(g.id)}
                    onChange={() => toggleGroup(g.id)}
                  />
                  <GroupBadge name={g.name} variant="plain" />
                </label>
              ))}
            </div>
            <button className="modal-btn-primary" onClick={handleSaveGroups} disabled={savingGroups}>
              {savingGroups && <ButtonLoader />}
              {savingGroups ? "Saving..." : "Save groups"}
            </button>
          </>
        )}
      </div>

      <ConfirmDialog
        open={Boolean(confirmAction)}
        title={confirmAction?.title || ""}
        message={confirmAction?.message || ""}
        confirmLabel={confirmAction?.confirmLabel || "Confirm"}
        tone={confirmAction?.tone || "danger"}
        busy={Boolean(confirmAction?.busy)}
        onConfirm={runConfirmAction}
        onCancel={() => !confirmAction?.busy && setConfirmAction(null)}
      />
    </div>
  );
}