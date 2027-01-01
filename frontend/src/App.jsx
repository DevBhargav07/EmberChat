import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { Toaster } from "sonner";
import { useState } from "react";

import { AuthProvider } from "./context/AuthContext";
import { ThemeProvider } from "./context/ThemeContext";
import ProtectedRoute from "./components/ProtectedRoute";
import Sidebar from "./components/Sidebar";

import Login from "./pages/Login";
import Register from "./pages/Register";
import ForgotPassword from "./pages/ForgotPassword";
import ResetPassword from "./pages/ResetPassword";
import Dashboard from "./pages/Dashboard";
import Users from "./pages/Users";
import NotFound from "./pages/NotFound";
import Topbar from "./components/Topbar";
import Profile from "./pages/Profile";
import UserDetail from "./pages/UserDetail";
import GroupsAdmin from "./pages/GroupsAdmin";
import RequirePermission from "./components/RequirePermission";
import RequirePermissionOrSelf from "./components/RequirePermissionorSelf";
import VisibilitySettings from "./pages/VisibilitySettings";
import Regions from "./pages/Regions";
import Chat from "./pages/Chat";

// Every logged-in page (Dashboard, Users, ...) gets wrapped in this:
// sidebar on the left, page content on the right. Add new protected
// pages by wrapping them the same way in the Routes below.
function AppLayout({ children }) {
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  return (
    <div className="app-shell">
      <Topbar onMenuClick={() => setMobileNavOpen((open) => !open)} />
      <div className="app-layout">
        <Sidebar
          mobileOpen={mobileNavOpen}
          onMobileClose={() => setMobileNavOpen(false)}
        />
        <main className="app-main">{children}</main>
      </div>
    </div>
  );
}

function App() {
  return (
    <AuthProvider>
      <ThemeProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/" element={<Login />} />
            <Route path="/login" element={<Login />} />
            <Route path="/signin" element={<Login />} />
            <Route path="/signup" element={<Register />} />
            <Route path="/register" element={<Register />} />
            <Route path="/forgot-password" element={<ForgotPassword />} />
            <Route path="/reset-password" element={<ResetPassword />} />

            <Route
              path="/dashboard"
              element={
                <ProtectedRoute>
                  <AppLayout>
                    <Dashboard />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
            <Route
              path="/users"
              element={
                <ProtectedRoute>
                  <RequirePermission permission="view_users">
                    <AppLayout>
                      <Users />
                    </AppLayout>
                  </RequirePermission>
                </ProtectedRoute>
              }
            />
            <Route
              path="/chat"
              element={
                <ProtectedRoute>
                  <AppLayout>
                    <Chat />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
            <Route
              path="/profile"
              element={
                <ProtectedRoute>
                  <AppLayout>
                    <Profile />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
            <Route
              path="/users/:id"
              element={
                <ProtectedRoute>
                   <RequirePermissionOrSelf permission="view_users">
                    <AppLayout>
                      <UserDetail />
                    </AppLayout>
                  </RequirePermissionOrSelf>
                </ProtectedRoute>
              }
            />
            <Route
              path="/chat/visibility"
              element={
                <ProtectedRoute>
                  <AppLayout>
                    <VisibilitySettings />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
            <Route
              path="/visibility"
              element={
                <ProtectedRoute>
                  <AppLayout>
                    <VisibilitySettings />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
            <Route
              path="/regions"
              element={
                <ProtectedRoute>
                  <AppLayout>
                    <Regions />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
            <Route
              path="/admin/regions"
              element={
                <ProtectedRoute>
                  <AppLayout>
                    <Regions />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
            <Route
              path="/admin/regions/"
              element={
                <ProtectedRoute>
                  <AppLayout>
                    <Regions />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
            <Route
              path="/admin/groups"
              element={
                <ProtectedRoute>
                  <RequirePermission permission="change_groups">
                    <AppLayout>
                      <GroupsAdmin />
                    </AppLayout>
                  </RequirePermission>
                </ProtectedRoute>
              }
            />

            {/* Catch-all: any unmatched URL shows the 404 page */}
            <Route path="*" element={<NotFound />} />
          </Routes>
        </BrowserRouter>

        {/* Global notification container. Every message uses one format. */}
        <Toaster position="top-right" closeButton />
      </ThemeProvider>
    </AuthProvider>
  );
}

export default App;
