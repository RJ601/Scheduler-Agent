// ---------------------------------------------------------------------------
// Entry point + page routes.
//   /                     -> Today's Focus (the existing App)
//   /schedule             -> Recurring schedule
//   /auth                 -> Sign up / Log in
//   /onboarding/profile   -> name + birthday
//   /onboarding/hobbies   -> hobbies
// Every page except /auth needs a login token, otherwise it redirects to /auth.
// ---------------------------------------------------------------------------

import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import App from "./App.jsx";
import AuthPage from "./pages/AuthPage.jsx";
import ProfilePage from "./pages/ProfilePage.jsx";
import HobbiesPage from "./pages/HobbiesPage.jsx";
import SchedulePage from "./pages/SchedulePage.jsx";
import PlanningPage from "./pages/PlanningPage.jsx";
import SettingsPage from "./pages/SettingsPage.jsx";
import CommitmentsPage from "./pages/CommitmentsPage.jsx";
import DeadlinesPage from "./pages/DeadlinesPage.jsx";
import { getToken } from "./auth.js";
import "./App.css";

// Wrapper: shows the page only if a token exists, else goes to /auth
function RequireAuth({ children }) {
  return getToken() ? children : <Navigate to="/auth" replace />;
}

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <BrowserRouter>
      <Routes>
        <Route path="/auth" element={<AuthPage />} />
        <Route path="/onboarding/profile" element={<RequireAuth><ProfilePage /></RequireAuth>} />
        <Route path="/onboarding/hobbies" element={<RequireAuth><HobbiesPage /></RequireAuth>} />
        <Route path="/onboarding/commitments" element={<RequireAuth><CommitmentsPage /></RequireAuth>} />
        <Route path="/weekly-plan" element={<RequireAuth><PlanningPage weekly /></RequireAuth>} />
        <Route path="/deadlines" element={<RequireAuth><DeadlinesPage /></RequireAuth>} />
        <Route path="/settings" element={<RequireAuth><SettingsPage /></RequireAuth>} />
        <Route path="/" element={<RequireAuth><App /></RequireAuth>} />
        <Route path="/schedule" element={<RequireAuth><SchedulePage /></RequireAuth>} />
        {/* Any unknown address goes to the home page */}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  </React.StrictMode>
);