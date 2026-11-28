import { useEffect, useRef, useState } from "react";
import { Sparkles } from "lucide-react";
import Workspace from "../components/Workspace";
import { DAYS } from "./CommitmentsPage";
import { api } from "../api";
import RepeatDays from "../components/RepeatDays";

const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

function todayIndex() {
  const weekday = new Intl.DateTimeFormat("en", { weekday: "short", timeZone: "Asia/Karachi" }).format(new Date());
  return DAYS.indexOf(weekday);
}

function DayStrip({ days, selected, onSelect, weekly }) {
  const selectedButton = useRef(null);
  const today = todayIndex();
  useEffect(() => {
    selectedButton.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [selected]);

  return <div className="planner-day-strip" role="group" aria-label="Day of the week">
    {days.map((day, i) => <button key={day} type="button"
      ref={i === selected ? selectedButton : null}
      className={`day${i === selected ? " selected" : ""}${i === today ? " is-today" : ""}`}
      aria-current={i === today ? "date" : undefined} aria-pressed={i === selected} onClick={() => onSelect(i)}>
      <span>{DAY_NAMES[i]}</span>
      {weekly && <span className="day-number">{Number(day.slice(-2))}</span>}
    </button>)}
  </div>;
}

function SlotEditor({ slots, setSlots, days, selectedDay, weekly }) {
  const name = weekly ? "task" : "activity";
  const fields = [
    ["day", "Day", days], ["start", "Starts", "time"], ["end", "Ends", "time"],
    [name, weekly ? "Task" : "Activity", "text"], ["kind", "Type", ["fixed", "work", "free", "misc"]],
  ];
  const change = (index, fields) =>
    setSlots(slots.map((slot, i) => i === index ? { ...slot, ...fields } : slot));

  return <div className="planner-form">
    <p className="status">For overnight slots, enter the day the slot starts and the time it ends the next morning.</p>
    {slots.map((slot, index) => (slot.day === selectedDay || (slot.recurring && slot.repeat_days.includes(selectedDay))) && <div className="planner-slot" key={slot.editorKey}>
      <div className="planner-row">
        {fields.filter(([key]) => key !== "day" || !slot.recurring).map(([key, label, values]) => <label key={key}>{label}
          {Array.isArray(values)
            ? <select value={slot[key]} onChange={(e) => change(index, { [key]: e.target.value })}>
                {values.map((v) => <option key={v}>{v}</option>)}
              </select>
            : <input required type={values} value={slot[key]} onChange={(e) => change(index, { [key]: e.target.value })} />}
        </label>)}
        <button type="button" className="modal-btn" onClick={() => setSlots(slots.filter((_, i) => i !== index))}>{slot.recurring ? "Remove repeating slot" : "Remove"}</button>
      </div>
      <RepeatDays slot={slot} options={days} labels={DAYS} activeDay={selectedDay}
        onChange={(fields) => change(index, fields)} />
      {weekly && <label>Details<textarea value={slot.details || ""} onChange={(e) => change(index, { details: e.target.value })} /></label>}
    </div>)}
    <button type="button" className="modal-btn" onClick={() => setSlots([...slots, {
      editorKey: crypto.randomUUID(), original_id: null, day: selectedDay, start: "", end: "",
      [name]: "", kind: weekly ? "work" : "free",
    }])}>Add time slot</button>
  </div>;
}

function weekDates(start) {
  if (!start) return [];
  return Array.from({ length: 7 }, (_, i) => {
    const day = new Date(start + "T00:00:00Z");
    day.setUTCDate(day.getUTCDate() + i);
    return day.toISOString().slice(0, 10);
  });
}

export default function PlanningPage({ weekly = false }) {
  const endpoint = weekly ? "/api/weekly" : "/api/schedule";
  const title = weekly ? "Weekly plan" : "Schedule";
  const [selected, setSelected] = useState(todayIndex);
  const [view, setView] = useState(null);
  const [draft, setDraft] = useState(null);
  const [revise, setRevise] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    let subscribed = true;
    api("GET", endpoint).then((value) => subscribed && setView(value))
      .catch((err) => subscribed && setError(err.message));
    return () => { subscribed = false; };
  }, [endpoint]);

  async function send(method, url, body) {
    setBusy(true);
    setError("");
    setSaved(false);
    try {
      setView(await api(method, url, body));
      setDraft(null);
      setSaved(method === "PUT");
      setRevise(false);
      setFeedback("");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  const data = view?.data;
  const dayOptions = weekly ? weekDates(data?.week_start) : DAYS;
  const days = dayOptions.map((day) => [day, weekly ? (data?.days[day] || []) :
    (data?.slots || []).filter((slot) => slot.day === day)]);

  const [selectedDay, entries] = days[selected] || [null, []];

  function edit() {
    setSaved(false);
    const rows = [];
    const groups = new Map();
    for (const [day, slots] of days) {
      for (const slot of slots) {
        const originalId = weekly ? slot.slot_id : `${day}@${slot.start}`;
        const row = { ...slot, day, original_id: originalId, editorKey: originalId };
        if (!slot.repeat_id) {
          rows.push(row);
          continue;
        }
        if (!groups.has(slot.repeat_id)) {
          const group = { ...row, editorKey: slot.repeat_id, recurring: true, repeat_days: [], originals: {} };
          groups.set(slot.repeat_id, group);
          rows.push(group);
        }
        const group = groups.get(slot.repeat_id);
        group.repeat_days.push(day);
        group.originals[day] = originalId;
      }
    }
    setDraft(rows);
  }

  function save(event) {
    event.preventDefault();
    const incomplete = draft.find((slot) => !slot.start || !slot.end || !(weekly ? slot.task : slot.activity)?.trim() ||
      (slot.recurring && !slot.repeat_days.length));
    if (incomplete) {
      setSelected(dayOptions.indexOf(incomplete.repeat_days?.[0] || incomplete.day));
      setError("Fill in the name and times for each slot and select days for repeating slots.");
      return;
    }
    const rows = draft.flatMap(({ editorKey, recurring, repeat_days, originals, ...slot }) => {
      const targets = recurring ? repeat_days : [slot.day];
      return targets.map((day, index) => ({
        ...slot, day,
        original_id: originals ? (originals[day] ?? null) :
          (day === slot.day || (!targets.includes(slot.day) && index === 0) ? slot.original_id : null),
        repeat_id: recurring ? editorKey : null,
      }));
    });
    send("PUT", endpoint, weekly ? { week_start: data.week_start, entries: rows } : { slots: rows });
  }

  return <Workspace title={title}>
    <div className="planner-heading">
      <div><h1>{title}</h1>
        <p>{view?.sample ? "" :
          weekly ? (data?.week_start ? `Week of ${data.week_start}` : "") : "Your recurring weekly timetable"}</p>
      </div>
      {view && !draft && !revise && <div className="planner-actions">
        <button className="modal-btn" disabled={busy} onClick={edit}>Edit {title.toLowerCase()}</button>
        {view.sample ? <button className="modal-btn primary" disabled={busy} onClick={() => send("POST", endpoint + "/generate")}>
        <Sparkles size={16} /> {busy ? "Generating…" : weekly ? "Generate weekly plan with AI" : "Generate schedule with AI"}
      </button> : <button className="modal-btn primary" disabled={busy || !view.canRevise} onClick={() => setRevise(true)}>
          <Sparkles size={16} /> {view.canRevise ? (weekly ? "Revise with AI" : "Reschedule with AI") : "No AI actions left today"}
        </button>}
      </div>}
    </div>
    {view?.sample && <p className="planner-panel sample-notice">This is an example {title.toLowerCase()}. Generate your own with AI or edit and save it to make it yours.</p>}
    {!!dayOptions.length && view && <DayStrip days={dayOptions} selected={selected} onSelect={setSelected} weekly={weekly} />}
    {saved && <p className="status planner-saved" role="status">Changes saved</p>}
    {error && <p className="status error" role="alert">{error}</p>}
    {!view && !error && <p className="status">Loading…</p>}
    {revise && <form className="planner-panel" onSubmit={(e) => { e.preventDefault(); send("POST", endpoint + "/revise", { feedback }); }}>
      <label>What would you like to change?<textarea value={feedback} onChange={(e) => setFeedback(e.target.value)} /></label>
      <div className="planner-actions">
        <button type="button" className="modal-btn" disabled={busy} onClick={() => setRevise(false)}>Cancel</button>
        <button className="modal-btn primary" disabled={busy}>{busy ? "Revising…" : "Request revision"}</button>
      </div>
    </form>}
    {weekly && !!data?.unscheduled?.length && <section className="planner-panel">
      <h2>Outstanding work without a time slot</h2>
      <ul>{data.unscheduled.map((task) => <li key={task.carryover_id}>{task.details}</li>)}</ul>
    </section>}
    {view && selectedDay && <form onSubmit={save} noValidate>
      {draft ? <section className="planner-panel"><SlotEditor slots={draft} setSlots={setDraft} days={dayOptions} selectedDay={selectedDay} weekly={weekly} /></section> :
        <section className="planner-panel planner-day" key={selectedDay} aria-label={DAY_NAMES[selected]}>
          <h2>{DAY_NAMES[selected]}{weekly && ` · ${selectedDay}`}</h2>
          {!entries.length && <p className="status">No time slots</p>}
          {entries.map((slot) => <div className="planner-slot" data-kind={slot.kind} key={slot.slot_id || slot.start}>
            <time>{slot.start}–{slot.end}{slot.end < slot.start ? " (+1 day)" : ""}</time>
            <strong>{weekly ? slot.task : slot.activity}</strong>
            {weekly && slot.details && <p>{slot.details}</p>}
          </div>)}
        </section>}
      {draft && <div className="planner-actions planner-save">
        <button type="button" className="modal-btn" disabled={busy} onClick={() => setDraft(null)}>Cancel</button>
        <button className="modal-btn primary" disabled={busy}>{busy ? "Saving…" : "Save changes"}</button>
      </div>}
    </form>}
  </Workspace>;
}
