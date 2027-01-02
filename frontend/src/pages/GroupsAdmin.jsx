import { useEffect, useMemo, useState } from "react";
import { notify } from "../lib/notify";
import {
  Trash2,
  Plus,
  ChevronDown,
  ChevronUp,
  ShieldCheck,
  KeyRound,
  Check,
  X,
} from "lucide-react";
import {
  getGroupsDetailed,
  createGroup,
  deleteGroup,
  getAllPermissions,
  createPermission,
} from "../api/auth";
import { getErrorMessage } from "@/api/errors";
import GroupBadge from "../components/GroupBadge";
import ConfirmDialog from "../components/ConfirmDialog";
import InfoTip from "../components/InfoTip";
import { PageLoader, ButtonLoader } from "../components/AppLoader";

export default function GroupsAdmin() {
  const [groups, setGroups] = useState([]);
  const [allPermissions, setAllPermissions] = useState([]);
  const [loading, setLoading] = useState(true);

  const [newGroupName, setNewGroupName] = useState("");
  const [newGroupPermIds, setNewGroupPermIds] = useState([]);
  const [creatingGroup, setCreatingGroup] = useState(false);
  const [showGroupPerms, setShowGroupPerms] = useState(false);
  const [permFilter, setPermFilter] = useState("");

  const [newPerm, setNewPerm] = useState({ codename: "", name: "", model_name: "", description: "" });
  const [creatingPerm, setCreatingPerm] = useState(false);

  const [deleteTarget, setDeleteTarget] = useState(null);
  const [deletingGroup, setDeletingGroup] = useState(false);

  const load = async () => {
    try {
      const [groupsRes, permsRes] = await Promise.all([
        getGroupsDetailed(),
        getAllPermissions(),
      ]);
      setGroups(groupsRes.data);
      setAllPermissions(permsRes.data);
    } catch (error) {
      notify.error(getErrorMessage(error, "Failed to load groups/permissions"));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const filteredPermissions = useMemo(() => {
    const term = permFilter.trim().toLowerCase();
    if (!term) return allPermissions;
    return allPermissions.filter(
      (p) =>
        p.codename?.toLowerCase().includes(term) ||
        p.name?.toLowerCase().includes(term)
    );
  }, [allPermissions, permFilter]);

  const toggleNewGroupPerm = (permId) => {
    setNewGroupPermIds((prev) =>
      prev.includes(permId) ? prev.filter((id) => id !== permId) : [...prev, permId]
    );
  };

  const handleCreateGroup = async () => {
    if (!newGroupName.trim()) {
      notify.error("Group name is required");
      return;
    }
    setCreatingGroup(true);
    try {
      await createGroup(newGroupName.trim(), newGroupPermIds);
      notify.success(`Group "${newGroupName.trim()}" created`);
      setNewGroupName("");
      setNewGroupPermIds([]);
      setShowGroupPerms(false);
      setPermFilter("");
      load();
    } catch (error) {
      notify.error(getErrorMessage(error, "Failed to create group"));
    } finally {
      setCreatingGroup(false);
    }
  };

  const confirmDeleteGroup = async () => {
    if (!deleteTarget) return;
    setDeletingGroup(true);
    try {
      await deleteGroup(deleteTarget.id);
      notify.success(`Deleted "${deleteTarget.name}"`);
      setGroups((prev) => prev.filter((g) => g.id !== deleteTarget.id));
      setDeleteTarget(null);
    } catch (error) {
      notify.error(getErrorMessage(error, "Failed to delete group"));
    } finally {
      setDeletingGroup(false);
    }
  };

  const handleCreatePermission = async () => {
    if (!newPerm.codename.trim() || !newPerm.name.trim() || !newPerm.model_name.trim()) {
      notify.error("Codename, name, and model name are required");
      return;
    }
    setCreatingPerm(true);
    try {
      await createPermission(
        newPerm.codename.trim(),
        newPerm.name.trim(),
        newPerm.model_name.trim(),
        newPerm.description.trim() || null
      );
      notify.success(`Permission "${newPerm.codename.trim()}" created`);
      setNewPerm({ codename: "", name: "", model_name: "", description: "" });
      load();
    } catch (error) {
      notify.error(getErrorMessage(error, "Failed to create permission"));
    } finally {
      setCreatingPerm(false);
    }
  };

  if (loading) {
    return (
      <div className="page-content">
        <PageLoader label="Loading groups..." />
      </div>
    );
  }

  return (
    <div className="page-content groups-admin-page">
      <div className="regions-page-header">
        <div className="regions-page-title">
          <span className="regions-page-icon groups-page-icon">
            <ShieldCheck size={22} />
          </span>
          <div>
            <div className="title-with-info">
              <h1>Groups &amp; Permissions</h1>
              <InfoTip
                title="About groups and permissions"
                text="Groups hold permissions. A user gets every permission of every group they belong to."
                sections={[
                  ["Existing groups:", "Each card lists its permissions. Use the trash button to delete a group."],
                  ["Create a new group:", "Type a name, pick permissions if you want, then Select. A new group starts with no users."],
                  ["Create a new permission:", "Codename is the check the backend uses (for example view_users). Model name groups related permissions (for example users). Display name is the readable label."],
                  ["Needed permissions:", "This page needs change_groups. Creating or deleting groups also needs add_groups or delete_groups."],
                ]}
              />
            </div>
            <p className="visibility-subtitle">
              Review existing groups, create new groups, and define permissions.
            </p>
          </div>
        </div>
      </div>

      {/* Existing groups */}
      <div className="profile-section">
        <div className="section-heading-row">
          <h2>Existing groups</h2>
          <span className="section-count-pill">{groups.length} groups</span>
        </div>
        {groups.length === 0 ? (
          <p className="profile-empty">No groups yet.</p>
        ) : (
          <div className="admin-group-list">
            {groups.map((g) => (
              <div key={g.id} className="admin-group-card">
                <div className="admin-group-card-header">
                  <div className="admin-group-title">
                    <GroupBadge name={g.name} variant="plain" />
                    <span className="admin-group-count">
                      {g.permissions.length} permission
                      {g.permissions.length === 1 ? "" : "s"}
                    </span>
                  </div>
                  <button
                    className="icon-btn icon-btn-danger"
                    title="Delete group"
                    onClick={() => setDeleteTarget(g)}
                  >
                    <Trash2 size={16} />
                  </button>
                </div>
                {g.permissions.length === 0 ? (
                  <p className="profile-empty">No permissions</p>
                ) : (
                  <div className="profile-tags admin-group-perms nice-scroll">
                    {g.permissions.map((p) => (
                      <span key={p} className="profile-tag">
                        {p}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Create a new group */}
      <div className="profile-section">
        <h2>Create a new group</h2>
        <div className="admin-form-card">
          <div className="admin-field">
            <label className="admin-field-label" htmlFor="new-group-name">
              Group name
            </label>
            <div className="admin-inline-create">
              <input
                id="new-group-name"
                type="text"
                placeholder="For example: Support"
                value={newGroupName}
                onChange={(e) => setNewGroupName(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleCreateGroup()}
                className="admin-input"
              />
              <button
                type="button"
                className="modal-btn-primary admin-create-btn"
                onClick={handleCreateGroup}
                disabled={creatingGroup}
              >
                {creatingGroup ? <ButtonLoader /> : <Plus size={15} />}
                {creatingGroup ? "Creating..." : "Create"}
              </button>
            </div>
          </div>

          <button
            type="button"
            className={`admin-collapsible-toggle ${showGroupPerms ? "open" : ""}`}
            onClick={() => setShowGroupPerms((prev) => !prev)}
            aria-expanded={showGroupPerms}
          >
            {showGroupPerms ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
            <span>
              {newGroupPermIds.length > 0
                ? `${newGroupPermIds.length} permission${newGroupPermIds.length === 1 ? "" : "s"} selected`
                : "Select permissions (optional)"}
            </span>
            {newGroupPermIds.length > 0 && (
              <span className="admin-collapsible-count">{newGroupPermIds.length}</span>
            )}
          </button>

          {showGroupPerms && (
            <div className="perm-picker">
              {allPermissions.length > 6 && (
                <input
                  type="text"
                  className="admin-input perm-picker-search"
                  placeholder="Search permissions..."
                  value={permFilter}
                  onChange={(e) => setPermFilter(e.target.value)}
                />
              )}
              <div className="perm-picker-scroll nice-scroll">
                {filteredPermissions.length === 0 ? (
                  <p className="profile-empty perm-picker-empty">
                    No permissions match your search.
                  </p>
                ) : (
                  filteredPermissions.map((p) => {
                    const checked = newGroupPermIds.includes(p.id);
                    return (
                      <label
                        key={p.id}
                        className={`perm-picker-item ${checked ? "checked" : ""}`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleNewGroupPerm(p.id)}
                        />
                        <span className="perm-picker-codename">{p.codename}</span>
                        {checked && <Check size={14} className="perm-picker-check" />}
                      </label>
                    );
                  })
                )}
              </div>
              {newGroupPermIds.length > 0 && (
                <button
                  type="button"
                  className="perm-picker-clear"
                  onClick={() => setNewGroupPermIds([])}
                >
                  <X size={13} />
                  Clear selection
                </button>
              )}
            </div>
          )}

        </div>
      </div>

      {/* Create a new permission */}
      <div className="profile-section">
        <h2>Create a new permission</h2>
        <div className="admin-form-card">
          <div className="admin-perm-inline">
            <div className="admin-field">
              <label className="admin-field-label" htmlFor="perm-codename">
                Codename
              </label>
              <input
                id="perm-codename"
                type="text"
                placeholder="e.g. view_reports"
                value={newPerm.codename}
                onChange={(e) => setNewPerm({ ...newPerm, codename: e.target.value })}
                className="admin-input"
              />
            </div>
            <div className="admin-field">
              <label className="admin-field-label" htmlFor="perm-model">
                Model name
              </label>
              <input
                id="perm-model"
                type="text"
                placeholder="e.g. reports"
                value={newPerm.model_name}
                onChange={(e) => setNewPerm({ ...newPerm, model_name: e.target.value })}
                className="admin-input"
              />
            </div>
            <div className="admin-field">
              <label className="admin-field-label" htmlFor="perm-name">
                Display name
              </label>
              <input
                id="perm-name"
                type="text"
                placeholder="e.g. Can view reports"
                value={newPerm.name}
                onChange={(e) => setNewPerm({ ...newPerm, name: e.target.value })}
                className="admin-input"
              />
            </div>
            <div className="admin-field">
              <label className="admin-field-label" htmlFor="perm-description">
                Description
              </label>
              <input
                id="perm-description"
                type="text"
                placeholder="Optional"
                value={newPerm.description}
                onChange={(e) => setNewPerm({ ...newPerm, description: e.target.value })}
                className="admin-input"
              />
            </div>
            <button
              type="button"
              className="modal-btn-primary admin-create-btn"
              onClick={handleCreatePermission}
              disabled={creatingPerm}
            >
              {creatingPerm ? <ButtonLoader /> : <KeyRound size={15} />}
              {creatingPerm ? "Creating..." : "Create"}
            </button>
          </div>
        </div>
      </div>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="Delete group"
        message={
          deleteTarget
            ? `Delete group "${deleteTarget.name}"? This cannot be undone.`
            : ""
        }
        confirmLabel="Delete"
        tone="danger"
        busy={deletingGroup}
        onConfirm={confirmDeleteGroup}
        onCancel={() => !deletingGroup && setDeleteTarget(null)}
      />
    </div>
  );
}
