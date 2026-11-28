import { useEffect, useState } from "react";
import Workspace from "../components/Workspace";
import { TimeSlots } from "./CommitmentsPage";
import { api } from "../api";

export default function SettingsPage() {
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    api("GET", "/api/settings").then(({ user, ...settings }) => setForm({
      displayName: user.displayName || user.fullName, birthday: user.birthday || "",
      hobbies: user.hobbies.join("\n"), constraints: settings.constraints || "",
      preferences: settings.preferences || "", refreshTime: settings.refreshTime || "00:00",
      slots: settings.slots || [],
    })).catch((err) => setError(err.message));
  }, []);

  function update(key, value) {
    setSaved(false);
    setForm((current) => ({ ...current, [key]: value }));
  }

  async function save(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api("PUT", "/api/settings", { ...form, hobbies: form.hobbies.split("\n") });
      setSaved(true);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return <Workspace title="Settings">
    <h1>Settings</h1>
    {error && <p className="status error" role="alert">{error}</p>}
    {form && <form className="planner-form" onSubmit={save}>
      <section className="planner-panel">
        <h2>Profile and planning</h2>
        <div className="planner-row">
          <label>Name<input required value={form.displayName} onChange={(e) => update("displayName", e.target.value)} /></label>
          <label>Birthday<input type="date" value={form.birthday} onChange={(e) => update("birthday", e.target.value)} /></label>
          <label>Daily to-do cutoff (Karachi time)<input type="time" required value={form.refreshTime} onChange={(e) => update("refreshTime", e.target.value)} /><small>AI review begins one hour after this time.</small></label>
        </div>
        <label>Hobbies (one per line)
          <textarea rows={3} value={form.hobbies} onChange={(e) => update("hobbies", e.target.value)} />
        </label>
        <label>Constraints
          <textarea rows={3} value={form.constraints} onChange={(e) => update("constraints", e.target.value)}
            placeholder="For example, don’t schedule study after 9 PM. Keep Friday evenings free." />
          <small>Enter rules the schedule must follow. Write a paragraph or put each rule on its own line.</small>
        </label>
        <label>Preferences
          <textarea rows={3} value={form.preferences} onChange={(e) => update("preferences", e.target.value)}
            placeholder="For example, I prefer studying in the morning and taking a break after class." />
          <small>Enter preferences the schedule should follow when possible. A paragraph or separate lines both work.</small>
        </label>
      </section>
      <TimeSlots slots={form.slots} onChange={(slots) => update("slots", slots)} />
      <TimeSlots slots={form.slots} onChange={(slots) => update("slots", slots)} work />
      <div className="planner-actions">
        <button className="modal-btn primary" disabled={busy}>{busy ? "Saving…" : "Save settings"}</button>
        {saved && <span role="status">Settings saved.</span>}
      </div>
    </form>}
  </Workspace>;
}
