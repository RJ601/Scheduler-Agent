// ---------------------------------------------------------------------------
// Sign up / Log in page.
//   Left panel : brand, headline and a STATIC preview of the Today's Focus
//                card (pure decoration, nothing in it is clickable).
//   Right panel: Sign up / Log in tabs and the form.
//
// Sign up  -> POST /api/auth/signup -> onboarding (name + birthday)
// Log in   -> POST /api/auth/login  -> home (or onboarding if it was never finished)
// ---------------------------------------------------------------------------

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Eye, EyeOff, ArrowRight, Check } from "lucide-react";
import { setToken } from "../auth.js";
import "../auth.css";

// Text for each tab. Edit the wording here if you want something different.
const COPY = {
  signup: {
    title: "Your fresh start is here.",
    sub: "Create your Pause account and take the next step toward a calmer, more focused day.",
    button: "Create account",
  },
  login: {
    title: "Welcome back.",
    sub: "Log in to pick up where you left off.",
    button: "Log in",
  },
};

// Fake data for the static preview card on the left
const PREVIEW_WEEK = [
  ["M", 12], ["T", 13], ["W", 14], ["T", 15], ["F", 16], ["S", 17], ["S", 18],
];
const PREVIEW_TASKS = [
  { title: "Revamp mobile workspace design", meta: "09:30 – 11:15 AM · Product Design", done: false },
  { title: "Read 2 chapters of Design Systems Handbook", meta: "06:00 PM · Personal", done: false },
  { title: "Morning meditation & hydration goal", meta: "Completed at 07:30 AM", done: true },
];

export default function AuthPage() {
  const navigate = useNavigate();

  const [mode, setMode] = useState("signup");   // "signup" or "login"
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPw, setShowPw] = useState(false);  // eye icon: show/hide password
  const [error, setError] = useState("");       // message shown above the button
  const [loading, setLoading] = useState(false);// true while the request runs

  const copy = COPY[mode];

  // Switching tabs clears any old error message
  const switchMode = (m) => {
    setMode(m);
    setError("");
  };

  // Runs when the form is submitted (button click or Enter key)
  const submit = async (e) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const res = await fetch(`/api/auth/${mode}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          mode === "signup" ? { fullName, email, password } : { email, password }
        ),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Something went wrong.");

      setToken(data.token); // remember the login
      // New accounts always go through onboarding. Returning users go home,
      // unless they never finished onboarding.
      if (mode === "signup" || !data.user.onboardingComplete) {
        navigate("/onboarding/profile");
      } else {
        navigate("/schedule");
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-page">
      {/* ================= LEFT PANEL ================= */}
      <section className="auth-left">
        <div className="auth-brand">
          <img src="/logo.png" alt="Pause logo" className="brand-logo" />
          <span className="brand-name">Pause</span>
        </div>

        <h2 className="auth-headline">Because you deserve it</h2>

        {/* Static preview card: aria-hidden because it is only decoration */}
        <div className="preview" aria-hidden="true">
          <div className="preview-top">
            <div>
              <div className="preview-date">THURSDAY, MAY 15</div>
              <div className="preview-title">Today's Focus</div>
            </div>
            <span className="pill">2 remaining</span>
          </div>

          <div className="preview-week">
            {PREVIEW_WEEK.map(([letter, num]) => (
              <div key={num} className={`preview-day ${num === 15 ? "selected" : ""}`}>
                <span>{letter}</span>
                <strong>{num}</strong>
              </div>
            ))}
          </div>

          {PREVIEW_TASKS.map((t) => (
            <div key={t.title} className="preview-task">
              <span className={`preview-check ${t.done ? "checked" : ""}`}>
                {t.done && <Check size={11} strokeWidth={3} />}
              </span>
              <div>
                <div className="preview-task-title">{t.title}</div>
                <div className="preview-task-meta">{t.meta}</div>
              </div>
            </div>
          ))}

          <div className="preview-progress">
            <div className="preview-bar"><div className="preview-bar-fill" /></div>
            <span>5 of 7 done</span>
          </div>
        </div>
      </section>

      {/* ================= RIGHT PANEL ================= */}
      <section className="auth-right">
        <div className="auth-form-wrap">
          {/* Tabs */}
          <div className="auth-tabs">
            <button
              type="button"
              className={mode === "signup" ? "active" : ""}
              onClick={() => switchMode("signup")}
            >
              Sign up
            </button>
            <button
              type="button"
              className={mode === "login" ? "active" : ""}
              onClick={() => switchMode("login")}
            >
              Log in
            </button>
          </div>

          <h1 className="auth-title">{copy.title}</h1>
          <p className="auth-sub">{copy.sub}</p>

          <form onSubmit={submit}>
            {/* Full name only exists on the sign up tab */}
            {mode === "signup" && (
              <label className="auth-field">
                <span>FULL NAME</span>
                <input
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Your name"
                  autoComplete="name"
                  required
                />
              </label>
            )}

            <label className="auth-field">
              <span>EMAIL ADDRESS</span>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                autoComplete="email"
                required
              />
            </label>

            <label className="auth-field">
              <span>PASSWORD</span>
              <div className="pw-wrap">
                <input
                  type={showPw ? "text" : "password"}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={mode === "signup" ? "Create a password" : "Your password"}
                  autoComplete={mode === "signup" ? "new-password" : "current-password"}
                  minLength={mode === "signup" ? 8 : undefined}
                  required
                />
                {/* Eye icon toggles between hidden and visible password */}
                <button
                  type="button"
                  className="pw-eye"
                  onClick={() => setShowPw((s) => !s)}
                  aria-label={showPw ? "Hide password" : "Show password"}
                >
                  {showPw ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>
            </label>

            {mode === "signup" && <p className="auth-hint">Use at least 8 characters.</p>}

            {error && <p className="auth-error">{error}</p>}

            <button type="submit" className="auth-submit" disabled={loading}>
              {loading ? "Please wait…" : copy.button}
              {!loading && <ArrowRight size={16} />}
            </button>
          </form>

          {/* Shortcut to the Log in tab (only shown while signing up) */}
          {mode === "signup" && (
            <p className="auth-switch">
              Already have an account?{" "}
              <button type="button" onClick={() => switchMode("login")}>Log in</button>
            </p>
          )}
        </div>
      </section>
    </div>
  );
}