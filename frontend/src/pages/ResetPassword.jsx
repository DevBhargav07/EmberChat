import { useEffect, useState } from "react";
import {
  Link,
  Navigate,
  useLocation,
  useNavigate,
  useSearchParams,
} from "react-router-dom";
import { notify } from "../lib/notify";
import { ArrowLeft, Eye, EyeOff, KeyRound, Lock, Mail, Moon, Sun } from "lucide-react";
import { confirmPasswordReset, validatePasswordResetToken } from "../api/auth";
import { getErrorMessage } from "../api/errors";
import { useAuth } from "../context/AuthContext";
import { useTheme } from "../context/ThemeContext";
import { PageLoader, ButtonLoader } from "../components/AppLoader";

export default function ResetPassword() {
  const [searchParams] = useSearchParams();
  const token = searchParams.get("token") || "";
  const location = useLocation();
  const email = location.state?.email || "";

  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [status, setStatus] = useState(token ? "checking" : "missing");
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState(false);

  const { isAuthenticated } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const navigate = useNavigate();

  useEffect(() => {
    if (!token) return undefined;
    let cancelled = false;
    validatePasswordResetToken(token)
      .then(() => {
        if (!cancelled) setStatus("ready");
      })
      .catch((error) => {
        if (cancelled) return;
        setMessage(getErrorMessage(error, "This reset link is invalid or expired."));
        setStatus("invalid");
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  if (isAuthenticated) {
    return <Navigate to="/dashboard" replace />;
  }

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!password || !confirmPassword) {
      notify.error("Please fill in both password fields");
      return;
    }
    if (password.length < 8) {
      notify.error("Password must be at least 8 characters");
      return;
    }
    if (password !== confirmPassword) {
      notify.error("Passwords do not match");
      return;
    }

    setLoading(true);
    try {
      const response = await confirmPasswordReset(token, password);
      notify.success(response.data?.message || "Password reset successfully.");
      navigate("/login", { replace: true });
    } catch (error) {
      const text = getErrorMessage(error, "Could not reset your password");
      setMessage(text);
      if (error.response?.status === 400) setStatus("invalid");
      notify.error(text);
    } finally {
      setLoading(false);
    }
  };

  const subtitle =
    status === "missing"
      ? "Open the reset link sent to your email to choose a new password."
      : status === "checking"
        ? "Checking your reset link..."
        : status === "invalid"
          ? "This reset link cannot be used."
          : "Enter a new password for your account.";

  return (
    <div className="auth-page">
      <button
        onClick={toggleTheme}
        className="auth-theme-btn"
        aria-label="Toggle theme"
        title={theme === "light" ? "Switch to dark mode" : "Switch to light mode"}
      >
        {theme === "light" ? <Moon size={18} /> : <Sun size={18} />}
      </button>

      <div className="auth-glow-top" />
      <div className="auth-glow-bottom" />

      <form onSubmit={handleSubmit} className="auth-card" noValidate>
        <div className="auth-header">
          <div className="auth-brand-badge">
            <KeyRound size={22} />
          </div>
          <h1 className="auth-title">Reset password</h1>
          <p className="auth-subtitle">{subtitle}</p>
        </div>

        {status === "missing" && (
          <div className="auth-form">
            {email && (
              <p className="auth-note">
                We sent a reset link to <strong>{email}</strong>. Open the link in
                that email to continue.
              </p>
            )}
            <Link to="/forgot-password" className="auth-btn auth-btn-link">
              <Mail size={16} />
              Send a new link
            </Link>
            <Link to="/login" className="auth-back-link">
              <ArrowLeft size={14} />
              Back to sign in
            </Link>
          </div>
        )}

        {status === "checking" && (
          <div className="auth-form">
            <PageLoader compact label="Checking your reset link..." />
          </div>
        )}

        {status === "invalid" && (
          <div className="auth-form">
            <p className="auth-note auth-note-error">
              {message || "This reset link is invalid or expired."}
            </p>
            <Link to="/forgot-password" className="auth-btn auth-btn-link">
              <Mail size={16} />
              Request a new link
            </Link>
            <Link to="/login" className="auth-back-link">
              <ArrowLeft size={14} />
              Back to sign in
            </Link>
          </div>
        )}

        {status === "ready" && (
          <div className="auth-form">
            <div className="form-group">
              <label className="form-label" htmlFor="new-password">
                New password
              </label>
              <div className="password-wrapper">
                <input
                  id="new-password"
                  type={showPassword ? "text" : "password"}
                  name="new-password"
                  autoComplete="new-password"
                  placeholder="At least 8 characters"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="form-input"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((p) => !p)}
                  className="eye-btn"
                  tabIndex={-1}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                >
                  {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                </button>
              </div>
            </div>

            <div className="form-group">
              <label className="form-label" htmlFor="confirm-password">
                Confirm new password
              </label>
              <div className="password-wrapper">
                <input
                  id="confirm-password"
                  type={showPassword ? "text" : "password"}
                  name="confirm-password"
                  autoComplete="new-password"
                  placeholder="Re-enter your new password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  className="form-input"
                />
              </div>
            </div>

            <button type="submit" disabled={loading} className="auth-btn">
              {loading ? <ButtonLoader /> : <Lock size={16} />}
              {loading ? "Resetting password..." : "Reset password"}
            </button>

            <Link to="/login" className="auth-back-link">
              <ArrowLeft size={14} />
              Back to sign in
            </Link>
          </div>
        )}
      </form>
    </div>
  );
}
