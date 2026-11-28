// ---------------------------------------------------------------------------
// Onboarding step 1: "What do we call you?" + birthday (optional).
// Saves to PUT /api/profile, then goes to the hobbies page.
// ---------------------------------------------------------------------------

import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowRight } from "lucide-react";
import { authFetch } from "../auth.js";
import "../auth.css";

// Today as "YYYY-MM-DD" (local time). Used so a birthday can't be in the future.
const todayStr = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

export default function ProfilePage() {
  const navigate = useNavigate();

  const [name, setName] = useState("");
  const [birthday, setBirthday] = useState("");   // "YYYY-MM-DD" or ""
  // The birthday box is a plain text box (so the placeholder is visible) that
  // turns into a date picker when clicked. This tracks which one it is now.
  const [dateType, setDateType] = useState("text");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  // If the user comes back to this page, show what they entered before
  useEffect(() => {
    authFetch("/api/auth/me")
      .then((r) => r.json())
      .then(({ user }) => {
        setName(user.displayName || "");
        if (user.birthday) {
          setBirthday(user.birthday);
          setDateType("date");
        }
      })
      .catch(() => {});
  }, []);

  const submit = async (e) => {
    e.preventDefault();
    setError("");
    setSaving(true);
    try {
      const res = await authFetch("/api/profile", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ displayName: name, birthday }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Something went wrong.");
      navigate("/onboarding/hobbies");
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="ob-page">
      <form className="ob-card" onSubmit={submit}>
        <label className="auth-field">
          <span>What do we call you?</span>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Name"
            autoFocus
          />
        </label>

        <label className="auth-field">
          <span>Let us celebrate you</span>
          <input
            type={dateType}
            value={birthday}
            max={todayStr()}
            placeholder="Birthday (optional)"
            onChange={(e) => setBirthday(e.target.value)}
            onFocus={() => setDateType("date")}                 /* show the date picker */
            onBlur={() => !birthday && setDateType("text")}     /* back to placeholder if empty */
          />
        </label>

        {error && <p className="auth-error">{error}</p>}

        <button type="submit" className="auth-submit" disabled={saving}>
          {saving ? "Please wait…" : "Next"}
          {!saving && <ArrowRight size={16} />}
        </button>
      </form>
    </div>
  );
}