import { useState } from "react";
import { Link, useNavigate, useLocation, Navigate } from "react-router-dom";
import { Eye, EyeOff, LogIn, Moon, Sun } from "lucide-react";
import { loginUser } from "../api/auth";
import { getErrorMessage } from "../api/errors";
import { notify } from "../lib/notify";
import { useAuth } from "../context/AuthContext";
import { useTheme } from "../context/ThemeContext";
import { ButtonLoader } from "../components/AppLoader";
import InfoTip from "../components/InfoTip";

export default function Login() {
  const [formData, setFormData] = useState({ email: "", password: "" });
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);

  const { login, isAuthenticated } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const navigate = useNavigate();
  const location = useLocation();

  if (isAuthenticated) {
    return <Navigate to="/dashboard" replace />;
  }

  // Only allow an internal path. Reject full URLs like "//evil.example".
  const from = location.state?.from;
  const redirectTo =
    typeof from === "string" && from.startsWith("/") && !from.startsWith("//")
      ? from
      : "/dashboard";

  const handleChange = (e) => {
    setFormData({ ...formData, [e.target.name]: e.target.value });
  };

  const handleSubmit = async (e) => {
    e.preventDefault();

    const email = formData.email.trim();
    if (!email || !formData.password) {
      notify.warning("Missing details", { description: "Please fill in both fields." });
      return;
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      notify.warning("Check your email", { description: "Please enter a valid email address." });
      return;
    }

    setLoading(true);
    try {
      const response = await loginUser(email, formData.password);
      const { access_token, username, permissions, groups, user_id, is_superuser } = response.data;

      login({
        access: access_token,
        username: username,
        permissions: permissions,
        groups: groups,
        user_id: user_id,
        is_superuser: is_superuser,
      });

      notify.success("Signed in", { description: `Welcome back, ${username}.` });
      navigate(redirectTo, { replace: true });
    } catch (error) {
      const detail = getErrorMessage(error, "");
      if (detail) {
        notify.error("Sign in failed", { description: detail });
      } else if (!error.response) {
        notify.error("Cannot reach the server", {
          description: "The server did not answer. Check your connection and try again.",
        });
      } else {
        notify.error("Sign in failed", {
          description: "The server returned an error. Please try again.",
        });
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-page">
      {/* Theme toggle, top-right */}
      <button
        onClick={toggleTheme}
        className="auth-theme-btn"
        aria-label="Toggle theme"
        title={theme === "light" ? "Switch to dark mode" : "Switch to light mode"}
      >
        {theme === "light" ? <Moon size={18} /> : <Sun size={18} />}
      </button>

      {/* Background ambient accents */}
      <div className="auth-glow-top" />
      <div className="auth-glow-bottom" />

      <form onSubmit={handleSubmit} className="auth-card" noValidate>
        <div className="auth-header">
          {/* <div className="auth-brand-badge">ChaT</div> */}
          <div className="title-with-info auth-title-row">
            <h1 className="auth-title">Welcome back</h1>
            <InfoTip
              title="Sign in help"
              text="Sign in with your email and password. New here? Click Sign up below to create an account."
              sections={[
                ["Forgot password?", "Click the link under the password box. We send a reset link to your email."],
                ["New account:", "Click Sign up. Use a username (5+ characters), a real email, and a password (8+ characters)."],
              ]}
            />
          </div>
          <p className="auth-subtitle">Sign in to continue to your account</p>
        </div>

        <div className="auth-form">
          <div className="form-group">
            <label className="form-label">Email</label>
            <input
              type="email"
              name="email"
              autoComplete="email"
              placeholder="you@gmail.com"
              value={formData.email}
              onChange={handleChange}
              className="form-input"
            />
          </div>

          <div className="form-group">
            <label className="form-label">Password</label>
            <div className="password-wrapper">
              <input
                type={showPassword ? "text" : "password"}
                name="password"
                autoComplete="current-password"
                placeholder="Enter your password"
                value={formData.password}
                onChange={handleChange}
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

          <div className="auth-forgot-row">
            <Link to="/forgot-password">Forgot password?</Link>
          </div>

          <button type="submit" disabled={loading} className="auth-btn">
            {loading ? <ButtonLoader /> : <LogIn size={16} />}
            {loading ? "Signing in..." : "Sign in"}
          </button>
        </div>

        <p className="auth-footer">
          Don't have an account?{" "}
          <Link to="/signup">Sign up</Link>
        </p>
      </form>
    </div>
  );
}