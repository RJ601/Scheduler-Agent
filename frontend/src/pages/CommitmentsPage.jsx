import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import RepeatDays from "../components/RepeatDays";

export const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export function TimeSlots({ slots, onChange, work = false }) {
  const type = work ? "job" : "course";
  const add = () => onChange([...slots, { type, day: "Mon", name: work ? "Job" : "", start: "", end: "" }]);
  return <section className="planner-panel">
    <h2>{work ? "Work hours" : "Course timetable"}</h2>
    <p className="status">For overnight slots, select the day they start.</p>
    {slots.map((slot, index) => slot.type === type && <div className="planner-slot" key={index}><div className="planner-row">
      {[
        ["name", "text", work ? "Work label" : "Course name"],
        ["day", "day", "Day"],
        ["start", "time", "Starts"],
        ["end", "time", "Ends"],
      ].filter(([key]) => key !== "day" || !slot.recurring).map(([key, input, label]) => {
        const update = (event) => onChange(slots.map((s, i) => i === index ? { ...s, [key]: event.target.value } : s));
        return <label key={key}>{label}
          {input === "day" ? <select value={slot[key]} onChange={update}>{DAYS.map((day) => <option key={day}>{day}</option>)}</select>
            : <input required type={input} value={slot[key]} onChange={update} />}
        </label>;
      })}
      <button type="button" className="modal-btn" onClick={() => onChange(slots.filter((_, i) => i !== index))}>Remove</button>
    </div>
      <RepeatDays slot={slot} options={DAYS} onChange={(fields) =>
        onChange(slots.map((row, i) => i === index ? { ...row, ...fields } : row))} />
    </div>)}
    <button type="button" className="modal-btn" onClick={add}>{work ? "Add work slot" : "Add course slot"}</button>
  </section>;
}

export default function CommitmentsPage() {
  const [slots, setSlots] = useState([]);
  const [coursesDone, setCoursesDone] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const navigate = useNavigate();

  useEffect(() => {
    api("GET", "/api/settings").then((settings) => {
      setSlots(settings.slots || []);
    }).catch((err) => setError(err.message)).finally(() => setBusy(false));
  }, []);

  async function submit(event) {
    event.preventDefault();
    if (slots.some((slot) => slot.type === (coursesDone ? "job" : "course") && slot.recurring && !slot.repeat_days.length)) {
      setError("Select at least one day for each recurring slot.");
      return;
    }
    if (!coursesDone) { setError(""); return setCoursesDone(true); }
    setBusy(true);
    setError("");
    try {
      await api("PUT", "/api/settings", { slots });
      navigate("/schedule", { replace: true });
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return <div className="ob-page">
    <form className="planner-form ob-card onboarding-commitments" onSubmit={submit}>
      <h1>{coursesDone ? "Do you also have a job?" : "When are your classes?"}</h1>
      <p>{coursesDone ? "Add any recurring hours you work." : "Add a course once and select the days it meets."} This step is optional.</p>
      <TimeSlots slots={slots} onChange={setSlots} work={coursesDone} />
      {error && <p className="status error" role="alert">{error}</p>}
      <div className="planner-actions">
        {coursesDone && <button type="button" className="modal-btn" onClick={() => setCoursesDone(false)}>Back</button>}
        <button className="modal-btn primary" disabled={busy}>{coursesDone ? "Open schedule" : "Continue"}</button>
      </div>
    </form>
  </div>;
}
