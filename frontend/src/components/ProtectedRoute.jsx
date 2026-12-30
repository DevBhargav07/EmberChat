import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "../context/AuthContext";

// Wrap any page that should only be visible to logged-in users
export default function ProtectedRoute({ children }) {
  const { isAuthenticated, initializing } = useAuth();
  const location = useLocation();

  // Wait for /users/me before showing a protected page, so permissions and
  // the user id are loaded from the server, not from browser storage.
  if (initializing) {
    return (
      <div className="page-content">
        <div className="users-loading">
          <div className="visibility-spinner" />
          <p>Loading session...</p>
        </div>
      </div>
    );
  }

  if (!isAuthenticated) {
    // Remember where they were trying to go (e.g. /users) in route "state".
    // Login.jsx reads this back after a successful login.
    return <Navigate to="/" state={{ from: location.pathname }} replace />;
  }

  return children;
}
