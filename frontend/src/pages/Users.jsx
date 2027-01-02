import { useEffect, useState, useMemo } from "react";
import { useNavigate } from "react-router-dom";
import { notify } from "../lib/notify";
import { Search, Users as UsersIcon, Shield, UserRound } from "lucide-react";
import { getAllUsers } from "../api/auth";
import { FormatDate } from "../components/FormatDate";
import GroupBadge from "../components/GroupBadge";
import InfoTip from "../components/InfoTip";
import { PageLoader } from "../components/AppLoader";

// One color pair per member, picked from the username so the same member
// always gets the same avatar icon color.
const AVATAR_COLORS = [
  { bg: "rgba(99, 102, 241, 0.15)", fg: "#6366f1" },
  { bg: "rgba(16, 185, 129, 0.15)", fg: "#10b981" },
  { bg: "rgba(245, 158, 11, 0.15)", fg: "#f59e0b" },
  { bg: "rgba(239, 68, 68, 0.15)", fg: "#ef4444" },
  { bg: "rgba(236, 72, 153, 0.15)", fg: "#ec4899" },
  { bg: "rgba(14, 165, 233, 0.15)", fg: "#0ea5e9" },
  { bg: "rgba(139, 92, 246, 0.15)", fg: "#8b5cf6" },
  { bg: "rgba(20, 184, 166, 0.15)", fg: "#14b8a6" },
];

function avatarColor(name) {
  const text = name || "U";
  let hash = 0;
  for (let i = 0; i < text.length; i++) {
    hash = (hash * 31 + text.charCodeAt(i)) % 100000;
  }
  return AVATAR_COLORS[hash % AVATAR_COLORS.length];
}

export default function Users() {
  const [users, setUsers] = useState([]);
  const [searchTerm, setSearchTerm] = useState("");
  const [loading, setLoading] = useState(true);
  const navigate = useNavigate();

  useEffect(() => {
    let ignore = false;

    const fetchUsers = async () => {
      try {
        const response = await getAllUsers();
        if (!ignore) {
          setUsers(response.data || []);
        }
      } catch (error) {
        if (!ignore) {
          notify.error(error.response?.data?.detail || "Failed to load users");
        }
      } finally {
        if (!ignore) {
          setLoading(false);
        }
      }
    };

    fetchUsers();

    return () => {
      ignore = true;
    };
  }, []);

  const filteredUsers = useMemo(() => {
    if (!searchTerm.trim()) return users;
    const term = searchTerm.toLowerCase();
    return users.filter(
      (u) =>
        u.username?.toLowerCase().includes(term) ||
        u.email?.toLowerCase().includes(term) ||
        u.groups?.some((g) => g.toLowerCase().includes(term))
    );
  }, [users, searchTerm]);

  return (
    <div className="page-content users-page">
      <div className="users-header-row">
        <div>
          <div className="users-title-badge">
            <div className="title-with-info">
              <h1>All Users</h1>
              <InfoTip
                title="About the directory"
                text="The directory lists every member. Open a row to view details, groups, and status."
                sections={[
                  ["Search:", "Filter by username, email or group name."],
                  ["Role:", "Admin means superuser. A superuser passes every permission check."],
                  ["Access:", "You need the view_users permission to open this page."],
                ]}
              />
            </div>
            <span className="users-count-tag">{users.length} members</span>
          </div>
          <p className="users-subtitle">
            Browse and manage all registered members across your organization.
          </p>
        </div>
      </div>

      <div className="users-toolbar">
        <div className="users-search-box">
          <Search size={16} className="users-search-icon" />
          <input
            type="text"
            className="users-search-input"
            placeholder="Search by username, email or group..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
          />
        </div>
      </div>

      {loading ? (
        <PageLoader label="Loading user directory..." />
      ) : filteredUsers.length === 0 ? (
        <div className="users-empty">
          <UsersIcon size={40} className="users-empty-icon" />
          <h3>No users found</h3>
          <p>
            {searchTerm
              ? `No users match "${searchTerm}". Try a different keyword.`
              : "No members are currently registered in the database."}
          </p>
        </div>
      ) : (
        <div className="users-table-container">
          <table className="users-table">
            <thead>
              <tr>
                <th>Username</th>
                <th>Email</th>
                <th>Role</th>
                <th>Groups</th>
                <th>Joined</th>
              </tr>
            </thead>
            <tbody>
              {filteredUsers.map((u) => {
                const color = avatarColor(u.username);
                return (
                  <tr
                    key={u.id}
                    className="users-table-row-clickable"
                    onClick={() => navigate(`/users/${u.id}`)}
                  >
                    <td>
                      <div className="users-td-username">
                        <span
                          className="users-table-avatar"
                          style={{ background: color.bg, color: color.fg }}
                          title={u.username}
                        >
                          <UserRound size={16} />
                        </span>
                        <span className="users-table-name">{u.username}</span>
                      </div>
                    </td>
                    <td className="users-td-email">{u.email}</td>
                    <td>
                      {u.is_superuser ? (
                        <span className="role-badge role-admin">
                          <Shield size={12} />
                          Admin
                        </span>
                      ) : (
                        <span className="role-badge role-member">Member</span>
                      )}
                    </td>
                    <td className="users-td-tags">
                      {u.groups?.length ? (
                        <div className="users-tags">
                          {u.groups.map((g) => (
                            <GroupBadge key={g} name={g} variant="pill" />
                          ))}
                        </div>
                      ) : (
                        <span className="users-td-muted">—</span>
                      )}
                    </td>
                    <td className="users-td-date">
                      <FormatDate timestamp={u.created_at} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
