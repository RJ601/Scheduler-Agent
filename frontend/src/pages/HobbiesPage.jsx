// ---------------------------------------------------------------------------
// Onboarding step 2: hobbies.
// Clicking the search box opens a dropdown of common hobbies. Typing filters
// the list, and if what you typed isn't in it you can add it as a new hobby.
// Chosen hobbies appear as chips below (click x to remove).
// "Next" saves to PUT /api/profile/hobbies and opens the commitments step.
// ---------------------------------------------------------------------------

import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Search, Plus, X, ArrowRight } from "lucide-react";
import { authFetch } from "../auth.js";
import "../auth.css";

// The "common hobbies" shown in the dropdown. Edit this list freely.
const COMMON_HOBBIES = [
  "Reading", "Writing", "Journaling", "Drawing", "Painting", "Photography",
  "Cooking", "Baking", "Gardening", "Hiking", "Walking", "Running", "Cycling",
  "Swimming", "Yoga", "Meditation", "Gym", "Football", "Cricket", "Badminton",
  "Chess", "Gaming", "Listening to music", "Singing", "Playing guitar",
  "Playing piano", "Dancing", "Traveling", "Watching movies", "Calligraphy",
  "Knitting", "Volunteering", "Learning languages", "Coding",
];

export default function HobbiesPage() {
  const navigate = useNavigate();

  const [hobbies, setHobbies] = useState([]);  // hobbies chosen so far
  const [query, setQuery] = useState("");      // text typed in the search box
  const [open, setOpen] = useState(false);     // is the dropdown visible?
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const boxRef = useRef(null);    // wraps search box + dropdown (for outside-click)
  const inputRef = useRef(null);  // the search input (to keep focus after picking)

  // If the user comes back to this page, show the hobbies they picked before
  useEffect(() => {
    authFetch("/api/auth/me")
      .then((r) => r.json())
      .then(({ user }) => setHobbies(user.hobbies || []))
      .catch(() => {});
  }, []);

  // Close the dropdown when the user clicks anywhere outside it
  useEffect(() => {
    const onDown = (e) => {
      if (boxRef.current && !boxRef.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);

  const q = query.trim();
  const lower = (s) => s.toLowerCase();

  // Already chosen? (ignores upper/lower case)
  const isChosen = (name) => hobbies.some((h) => lower(h) === lower(name));

  // Common hobbies that match the typed text and are not chosen yet
  const matches = COMMON_HOBBIES.filter((h) => !isChosen(h) && lower(h).includes(lower(q)));

  // Show "Add <typed text>" only if it is new (not chosen, not in the common list)
  const canAdd = q && !isChosen(q) && !COMMON_HOBBIES.some((h) => lower(h) === lower(q));

  // Adds a hobby, clears the search box, keeps the dropdown open for more
  const addHobby = (name) => {
    setHobbies((prev) => [...prev, name]);
    setQuery("");
    inputRef.current?.focus();
  };

  const removeHobby = (name) => setHobbies((prev) => prev.filter((h) => h !== name));

  // Enter in the search box: add the typed text if it's new, else the first match
  const onKeyDown = (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault(); // don't submit anything
    if (canAdd) addHobby(q);
    else if (q && matches[0]) addHobby(matches[0]);
  };

  // Next button: save and move to the timetable
  const next = async () => {
    setError("");
    setSaving(true);
    try {
      const res = await authFetch("/api/profile/hobbies", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ hobbies }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Something went wrong.");
      navigate("/onboarding/commitments");
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="ob-page">
      <div className="ob-card">
        <div className="auth-field">
          <span>What do you enjoy?</span>

          {/* Search box + dropdown */}
          <div className="hobby-search" ref={boxRef}>
            <div className="hobby-input">
              <Search size={15} />
              <input
                ref={inputRef}
                value={query}
                onChange={(e) => { setQuery(e.target.value); setOpen(true); }}
                onFocus={() => setOpen(true)}
                onKeyDown={onKeyDown}
                placeholder="Search hobbies"
              />
            </div>

            {open && (
              <div className="hobby-dropdown">
                {/* "Add" option for something that isn't in the list */}
                {canAdd && (
                  <button type="button" className="hobby-option add" onClick={() => addHobby(q)}>
                    <Plus size={14} /> Add “{q}”
                  </button>
                )}
                {matches.map((h) => (
                  <button type="button" key={h} className="hobby-option" onClick={() => addHobby(h)}>
                    {h}
                  </button>
                ))}
                {!canAdd && matches.length === 0 && (
                  <div className="hobby-empty">No more hobbies to show.</div>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Chosen hobbies */}
        {hobbies.length > 0 && (
          <div className="chips">
            {hobbies.map((h) => (
              <span key={h} className="chip">
                {h}
                <button type="button" onClick={() => removeHobby(h)} aria-label={`Remove ${h}`}>
                  <X size={12} />
                </button>
              </span>
            ))}
          </div>
        )}

        {error && <p className="auth-error">{error}</p>}

        <button type="button" className="auth-submit" onClick={next} disabled={saving}>
          {saving ? "Please wait…" : "Next"}
          {!saving && <ArrowRight size={16} />}
        </button>
      </div>
    </div>
  );
}