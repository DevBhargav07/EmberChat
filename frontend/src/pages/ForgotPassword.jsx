import { useState } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { notify } from "../lib/notify";
import { ArrowLeft, Mail, Moon, Sun } from "lucide-react";
import { requestPasswordReset } from "../api/auth";
import { getErrorMessage } from "../api/errors";
import { useAuth } from "../context/AuthContext";
import { useTheme } from "../context/ThemeContext";
import { ButtonLoader } from "../components/AppLoader";

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export default function ForgotPassword() {
  const [email, setEmail] = useState("");
  const [loading, setLoading] = useState(false);

  const { isAuthenticated } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const navigate = useNavigate();

  if (isAuthenticated) {
    return <Navigate to="/dashboard" replace />;
  }

  const handleSubmit = async (e) => {
    e.preventDefault();
    const trimmed = email.trim();

    if (!trimmed) {
      notify.error("Please enter your email address");
      return;
    }
    if (!EMAIL_PATTERN.test(trimmed)) {
      notify.error("Please enter a valid email address");
      return;
    }

    setLoading(true);
    try {
      const response = await requestPasswordReset(trimmed);
      const data = response.data || {};

      // Local development without SMTP: go straight to the reset page.
      if (data.reset_link) {
        const link = new URL(data.reset_link, window.location.origin);
        notify.success("Email validated. Continue to reset your password.");
        navigate(`${link.pathname}${link.search}`, { replace: true });
        return;
      }

      notify.success(data.message || "Password reset link sent to your email.");
      navigate("/reset-password", { replace: true, state: { email: trimmed } });
    } catch (error) {
      notify.error(getErrorMessage(error, "Could not send the reset link"));
    } finally {
      setLoading(false);
    }
  };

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
            <Mail size={22} />
          </div>
          <h1 className="auth-title">Forgot password?</h1>
          <p className="auth-subtitle">
            Enter your email. We will validate it, then send a reset link.
          </p>
        </div>

        <div className="auth-form">
          <div className="form-group">
            <label className="form-label" htmlFor="forgot-email">
              Email
            </label>
            <input
              id="forgot-email"
              type="email"
              name="email"
              autoComplete="email"
              placeholder="you@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="form-input"
            />
          </div>

          <button type="submit" disabled={loading} className="auth-btn">
            {loading ? <ButtonLoader /> : <Mail size={16} />}
            {loading ? "Validating email..." : "Send reset link"}
          </button>

          <Link to="/login" className="auth-back-link">
            <ArrowLeft size={14} />
            Back to sign in
          </Link>
        </div>
      </form>
    </div>
  );
}
