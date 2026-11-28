// ---------------------------------------------------------------------------
// Pause - "Today's Focus" page
//
// Data flow:
//   1. On load, fetch today's todo JSON from the backend (/api/todos/today).
//   2. Use its "items" array as the task list (deleted items are already
//      filtered out by the backend).
//   3. Split tasks into "Due Today" (not completed) and "Completed".
//   4. Add / edit / delete are sent to the backend, which saves them to the
//      JSON file on disk. We update the page only AFTER the backend confirms,
//      so what you see always matches what is on disk.
//   5. Checking a task saves the completion state.
//   6. Clicking a task opens a popup with its full details (and an Edit mode).
// ---------------------------------------------------------------------------

import { useEffect, useMemo, useRef, useState } from "react";
import {
  CheckSquare, Search, ArrowUp,
  Trash2, ChevronRight, Clock, Flag, Eye, EyeOff, Check, ListChecks,
  X, Pencil,
} from "lucide-react";
import Sidebar from "./components/Sidebar.jsx";
import { api } from "./api";
import { authFetch } from "./auth";
import { ProfileMenu } from "./components/Workspace";

// ------------------------------- HELPERS -----------------------------------

// A stored task has no separate title, only a long "details" string like:
//   "1. Review pending minor tasks. 2. Organize workspace. Expected output: ..."
// This splits it into: title (first step), steps (all numbered steps),
// and expected (the text after "Expected output:").
function parseDetails(details = "") {
  // Everything before "Expected output:" is the steps, everything after is the result
  const [stepsPart, ...rest] = details.split(/Expected output:/i);
  const expected = rest.join("").trim();

  // Split on "1. ", "2. ", ... and drop empty pieces
  const steps = stepsPart
    .split(/\s*\d+\.\s+/)
    .map((s) => s.trim())
    .filter(Boolean);

  // Title = first step without its trailing full stop.
  // If the text isn't numbered at all, the whole text is the title.
  const rawTitle = steps[0] || stepsPart.trim() || "Untitled task";
  const title = rawTitle.replace(/\.+$/, "");

  return { title, steps, expected };
}

// "15:00" -> { text: "03:00", meridiem: "PM" }
function to12h(hhmm) {
  const [h, m] = hhmm.split(":").map(Number);
  return {
    text: `${String(h % 12 || 12).padStart(2, "0")}:${String(m).padStart(2, "0")}`,
    meridiem: h >= 12 ? "PM" : "AM",
  };
}

// "15:00-17:00" -> "03:00 - 05:00 PM"; "11:00-13:00" -> "11:00 AM - 01:00 PM"
function formatSlot(slot) {
  if (!slot) return "Anytime";
  const [a, b] = slot.split("-");
  const start = to12h(a.trim());
  if (!b) return `${start.text} ${start.meridiem}`; // only a start time given
  const end = to12h(b.trim());
  // Show the AM/PM only once when both times share it
  return start.meridiem === end.meridiem
    ? `${start.text} - ${end.text} ${end.meridiem}`
    : `${start.text} ${start.meridiem} - ${end.text} ${end.meridiem}`;
}

// Sort key: tasks with a time slot sort by start time; tasks without go last
const slotKey = (t) => t.time_slot || "99:99";

// Priority order used by the "Priority" button in the add-task bar
const PRIORITIES = ["low", "medium", "high"];
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);

// Letters for the week strip (week starts on Monday, like the design)
const WEEKDAY_LETTERS = ["M", "T", "W", "T", "F", "S", "S"];

// Builds the 7 days (Mon-Sun) of the week that contains "today"
function getWeek(today) {
  const mondayOffset = (today.getDay() + 6) % 7; // getDay(): Sun=0 -> we want Mon=0
  const monday = new Date(today);
  monday.setDate(today.getDate() - mondayOffset);
  return WEEKDAY_LETTERS.map((letter, i) => {
    const d = new Date(monday);
    d.setDate(monday.getDate() + i);
    return {
      letter,
      dayNumber: d.getDate(),
      isToday: d.toDateString() === today.toDateString(),
    };
  });
}

// ----------------------------- TASK CARD -----------------------------------

// One task row. Used for both "Due Today" and "Completed" lists.
// Clicking anywhere on the card opens the details popup.
function TaskCard({ task, onToggle, onDelete, onOpen }) {
  return (
    <div
      className={`task-card ${task.completed ? "is-done" : ""}`}
      onClick={() => onOpen(task.id)}
    >
      <div className="task-row">
        {/* Round checkbox: toggles completed state.
            stopPropagation stops the click from also opening the popup. */}
        <button
          className={`checkbox ${task.completed ? "checked" : ""}`}
          onClick={(e) => {
            e.stopPropagation();
            onToggle(task.id);
          }}
          aria-label={task.completed ? "Mark as not done" : "Mark as done"}
        >
          {task.completed && <Check size={14} strokeWidth={3} />}
        </button>

        {/* Title + small meta lines (time slot, number of steps) */}
        <div className="task-main">
          <div className="task-title">{task.title}</div>
          {task.sample && <span className="task-meta">Sample task</span>}
          <div className="task-meta">
            <Clock size={12} /> {formatSlot(task.time_slot)}
          </div>
          {task.steps.length > 1 && (
            <div className="task-meta">
              <ListChecks size={12} /> {task.steps.length} steps
            </div>
          )}
        </div>

        {/* Delete button + chevron (the chevron is just a visual hint) */}
        <div className="task-actions">
          <button
            className="icon-btn"
            onClick={(e) => {
              e.stopPropagation(); // don't open the popup when deleting
              onDelete(task.id);
            }}
            aria-label="Delete task"
          >
            <Trash2 size={15} />
          </button>
          <span className="icon-btn chevron"><ChevronRight size={16} /></span>
        </div>
      </div>
    </div>
  );
}

// ----------------------------- TASK POPUP ----------------------------------

// Popup with the full details of one task.
// Two modes: view (default) and edit (after clicking "Edit").
function TaskModal({ task, onClose, onSave }) {
  const [project, setProject] = useState(null);
  const [projectError, setProjectError] = useState("");
  useEffect(() => {
    if (!task.project_id) return;
    let active = true;
    api("GET", `/api/todos/today/items/${encodeURIComponent(task.id)}/project`)
      .then((value) => { if (active) setProject(value); })
      .catch((error) => { if (active) setProjectError(error.message); });
    return () => { active = false; };
  }, [task.id, task.project_id]);

  async function downloadAttachment(file) {
    setProjectError("");
    try {
      const response = await authFetch(`/api/projects/${encodeURIComponent(project.id)}/attachments/${file.index}`);
      if (!response.ok) throw new Error("Could not download this attachment.");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = file.name.split(/[\\/]/).pop();
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      setProjectError(error.message);
    }
  }
  const [editing, setEditing] = useState(false); // false = view, true = edit form
  const [saving, setSaving] = useState(false);   // disables Save while request runs

  // Draft values for the edit form (start as the task's current values)
  const [slotFrom, slotTo] = (task.time_slot || "").split("-");
  const [draftDetails, setDraftDetails] = useState(task.details);
  const [draftPriority, setDraftPriority] = useState(task.priority || "medium");
  const [draftFrom, setDraftFrom] = useState(slotFrom || "");
  const [draftTo, setDraftTo] = useState(slotTo || "");

  // Close the popup when Escape is pressed
  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  // Sends the edited values to the backend, then goes back to view mode
  const save = async () => {
    if (!draftDetails.trim()) return; // don't allow empty text
    setSaving(true);
    const time_slot = draftFrom && draftTo ? `${draftFrom}-${draftTo}` : draftFrom || null;
    const ok = await onSave(task.id, {
      details: draftDetails,
      priority: draftPriority,
      time_slot,
    });
    setSaving(false);
    if (ok) setEditing(false);
  };

  return (
    // Clicking the dark background closes the popup
    <div className="modal-overlay" onClick={onClose}>
      {/* stopPropagation: clicks inside the popup must not close it */}
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h3>{editing ? "Edit task" : task.title}</h3>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>

        {!editing ? (
          // ---------- VIEW MODE ----------
          <>
            {/* Small badges showing what the user did to this task */}
            {(task.source === "user_added" || task.edited_by_user) && (
              <div className="badges">
                {task.source === "user_added" && <span className="badge">Added by you</span>}
                {task.edited_by_user && <span className="badge">Edited by you</span>}
              </div>
            )}

            <div className="modal-meta">
              <span><Clock size={13} /> {formatSlot(task.time_slot)}</span>
              <span><Flag size={13} /> {cap(task.priority || "medium")} priority</span>
              <span>{task.completed ? "Completed" : "Pending"}</span>
            </div>

            {task.steps.length > 1 ? (
              <>
                <div className="modal-label">Steps</div>
                <ol className="modal-steps">
                  {task.steps.map((s, i) => <li key={i}>{s}</li>)}
                </ol>
              </>
            ) : (
              <p className="modal-text">{task.details}</p>
            )}

            {task.expected && (
              <>
                <div className="modal-label">Expected output</div>
                <p className="modal-text">{task.expected}</p>
              </>
            )}

            {project && <section className="planner-slot">
              <h4>{project.title}</h4>
              {project.deadline && <p>Due {project.deadline}</p>}
              {project.details && <p className="project-description">{project.details}</p>}
              {project.module && <>
                <h4>{project.module.title}</h4>
                <p>{project.module.description}</p>
                {!!project.module.study_resources?.length && <ul>
                  {project.module.study_resources.map((resource, index) => <li key={index}>{resource}</li>)}
                </ul>}
              </>}
              {!!project.attachments.length && <ul className="project-attachments">
                {project.attachments.map((file) => <li key={file.index}>
                  <button type="button" className="modal-btn" onClick={() => downloadAttachment(file)}>{file.name}</button>
                </li>)}
              </ul>}
            </section>}
            {projectError && <p role="alert" className="status error">{projectError}</p>}
            <div className="modal-actions">
              <button className="modal-btn primary" onClick={() => setEditing(true)}>
                <Pencil size={13} /> Edit
              </button>
            </div>
          </>
        ) : (
          // ---------- EDIT MODE ----------
          <>
            <div className="modal-label">Details</div>
            <textarea
              className="modal-textarea"
              value={draftDetails}
              onChange={(e) => setDraftDetails(e.target.value)}
              rows={6}
            />

            <div className="modal-label">Priority</div>
            <select
              className="modal-input"
              value={draftPriority}
              onChange={(e) => setDraftPriority(e.target.value)}
            >
              {PRIORITIES.map((p) => <option key={p} value={p}>{cap(p)}</option>)}
            </select>

            <div className="modal-label">Time</div>
            <div className="modal-times">
              <input type="time" className="modal-input" value={draftFrom} onChange={(e) => setDraftFrom(e.target.value)} />
              <span>to</span>
              <input type="time" className="modal-input" value={draftTo} onChange={(e) => setDraftTo(e.target.value)} />
            </div>

            <div className="modal-actions">
              <button className="modal-btn" onClick={() => setEditing(false)}>Cancel</button>
              <button className="modal-btn primary" onClick={save} disabled={saving}>
                {saving ? "Saving…" : "Save"}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

// -------------------------------- APP --------------------------------------

export default function App() {
  // ---- data state ----
  const [sample, setSample] = useState(false);
  const [workDate, setWorkDate] = useState("");
  const [generated, setGenerated] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [tasks, setTasks] = useState([]);       // raw items from the JSON file
  const [loading, setLoading] = useState(true); // true while fetching
  const [error, setError] = useState("");       // error if the initial load fails
  const [actionError, setActionError] = useState(""); // error if add/edit/delete fails

  // ---- UI state ----
  const [query, setQuery] = useState("");              // search box text
  const [hideCompleted, setHideCompleted] = useState(false); // "Hide" toggle
  const [selectedId, setSelectedId] = useState(null);  // id of the task shown in the popup

  // ---- "add new task" bar state ----
  const [newText, setNewText] = useState("");          // task text
  const [newPriority, setNewPriority] = useState(null);// null until clicked
  const [timeOpen, setTimeOpen] = useState(false);     // time popover visible?
  const [newFrom, setNewFrom] = useState("");          // start time "HH:MM"
  const [newTo, setNewTo] = useState("");              // end time "HH:MM"

  const searchRef = useRef(null); // lets Ctrl/Cmd+K focus the search box

  // Real "today" in the browser (used for the date label and week strip)
  const today = useMemo(() => workDate ? new Date(workDate + "T12:00:00") : new Date(), [workDate]);
  const week = useMemo(() => getWeek(today), [today]);
  const dateLabel = today
    .toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" })
    .toUpperCase();

  // Fetch today's todo data once when the page loads
  useEffect(() => {
    let current = true;
    const load = () => api("GET", "/api/todos/today")
      .then((data) => {
        if (!current) return;
        setTasks(data.items);
        setSample(data.sample);
        setWorkDate(data.date);
        setGenerated(!!data.generated_at && !data.sample);
        setError("");
      })
      .catch((err) => current && setError(err.message))
      .finally(() => current && setLoading(false));
    load();
    const timer = setInterval(load, 60_000);
    return () => { current = false; clearInterval(timer); };
  }, []);

  async function generate() {
    setGenerating(true);
    setActionError("");
    try {
      const data = await api("POST", generated ? "/api/todos/today/refresh" : "/api/todos/today/generate");
      setTasks(data.items);
      setSample(data.sample);
      setWorkDate(data.date);
      setGenerated(true);
    } catch (err) {
      setActionError(err.message);
    } finally {
      setGenerating(false);
    }
  }

  // Keyboard shortcut: Ctrl+K / Cmd+K focuses the search box
  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        searchRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Add title/steps/expected to each task, then apply the search filter
  const visibleTasks = useMemo(() => {
    const q = query.trim().toLowerCase();
    return tasks
      .map((t) => ({ ...t, ...parseDetails(t.details), ...(t.project_id ? { title: t.details } : {}) }))
      .filter(
        (t) =>
          !q ||
          [t.details, t.priority, t.time_slot].some((v) => (v || "").toLowerCase().includes(q))
      )
      .sort((a, b) => slotKey(a).localeCompare(slotKey(b))); // earliest first
  }, [tasks, query]);

  const due = visibleTasks.filter((t) => !t.completed);
  const done = visibleTasks.filter((t) => t.completed);

  // The task shown in the popup. Looked up in ALL tasks (not the search-filtered
  // list) so the popup doesn't vanish if the search text hides the task.
  const selectedRaw = tasks.find((t) => t.id === selectedId);
  const selected = selectedRaw ? { ...selectedRaw, ...parseDetails(selectedRaw.details) } : null;

  // Progress ring uses ALL tasks (not just search results)
  const totalCount = tasks.length;
  const doneCount = tasks.filter((t) => t.completed).length;
  const pendingCount = totalCount - doneCount;
  const percent = totalCount ? Math.round((doneCount / totalCount) * 100) : 0;

  // SVG ring maths: circumference of a circle with radius 34
  const RADIUS = 34;
  const CIRC = 2 * Math.PI * RADIUS;

  // ---- actions ----

  const toggleTask = (id) => saveEdit(id, { completed: !tasks.find((t) => t.id === id)?.completed });

  // Delete: backend marks it deleted (stays in the file), then we hide it here
  const deleteTask = async (id) => {
    try {
      await api("DELETE", `/api/todos/today/items/${id}`);
      setTasks((prev) => prev.filter((t) => t.id !== id));
      if (!tasks.some((task) => task.id !== id && task.sample)) setSample(false);
      if (selectedId === id) setSelectedId(null);
      setActionError("");
    } catch (err) {
      setActionError(err.message);
    }
  };

  // Edit: backend saves the change (+ original version), returns the updated task.
  // Returns true/false so the popup knows whether to leave edit mode.
  const saveEdit = async (id, changes) => {
    try {
      const updated = await api("PATCH", `/api/todos/today/items/${id}`, changes);
      setTasks((prev) => prev.map((t) => (t.id === id ? updated : t)));
      setActionError("");
      return true;
    } catch (err) {
      setActionError(err.message);
      return false;
    }
  };

  // Priority button cycles: (none) -> low -> medium -> high -> low ...
  const cyclePriority = () =>
    setNewPriority((cur) =>
      cur === null ? "low" : PRIORITIES[(PRIORITIES.indexOf(cur) + 1) % PRIORITIES.length]
    );

  // Add: backend saves the task (marked as added by user) and returns it
  const addTask = async () => {
    const text = newText.trim();
    if (!text) return; // ignore empty input
    const slot = newFrom && newTo ? `${newFrom}-${newTo}` : newFrom || null;
    try {
      const created = await api("POST", "/api/todos/today/items", {
        details: text,
        priority: newPriority || "medium",
        time_slot: slot,
      });
      setTasks((prev) => [...prev.filter((task) => !task.sample), created]);
      setSample(false);
      setActionError("");
      // Reset the add-task bar
      setNewText("");
      setNewPriority(null);
      setNewFrom("");
      setNewTo("");
      setTimeOpen(false);
    } catch (err) {
      setActionError(err.message);
    }
  };

  // ------------------------------ RENDER -----------------------------------
  return (
    <div className="app">
      {/* ------------ SIDEBAR ------------ */}
      <Sidebar />

      {/* ------------ MAIN AREA ------------ */}
      <main className="main">
        {/* Top bar: page name on the left, guide and profile on the right */}
        <header className="topbar">
          <div className="crumb"><CheckSquare size={14} /> Tasks</div>
          <div className="topbar-right">
            <ProfileMenu />
          </div>
        </header>

        <section className="content">
          <div className="date-label">{dateLabel}</div>
          <div className="planner-heading">
            <div><h1>Today's Focus</h1>{sample && <p>Sample to-do list. Try checking off an example, add your own task, or create your list from the weekly plan.</p>}</div>
            <button className="modal-btn primary" disabled={loading || generating} onClick={generate}>
              {generating ? "Creating…" : "Create to-do from weekly plan"}
            </button>
          </div>

          {/* Week strip + progress ring */}
          <div className="hero">
            <div className="week">
              {week.map((d, i) => (
                <div key={i} className={`day ${d.isToday ? "selected" : ""}`}>
                  <span className="day-letter">{d.letter}</span>
                  <span className="day-number">{d.dayNumber}</span>
                  <span className="day-dot">{d.isToday ? "•" : ""}</span>
                </div>
              ))}
            </div>

            <div className="progress-card">
              <div className="ring">
                <svg width="84" height="84" viewBox="0 0 84 84">
                  {/* Light grey-green track */}
                  <circle cx="42" cy="42" r={RADIUS} className="ring-track" />
                  {/* Dark arc whose length = completion percent */}
                  <circle
                    cx="42" cy="42" r={RADIUS}
                    className="ring-fill"
                    strokeDasharray={CIRC}
                    strokeDashoffset={CIRC * (1 - percent / 100)}
                    transform="rotate(-90 42 42)" /* start the arc at 12 o'clock */
                  />
                </svg>
                <div className="ring-text">
                  <strong>{percent}%</strong>
                  <span>done</span>
                </div>
              </div>
              <div className="progress-stats">
                <strong>{pendingCount} pending</strong>
                <span>{doneCount} accomplished</span>
              </div>
            </div>
          </div>

          {/* Search + add-task bar */}
          <div className="bars">
            <div className="search">
              <Search size={15} />
              <input
                ref={searchRef}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search tasks, notes, or tags..."
              />
              <kbd>⌘K</kbd>
            </div>

            <div className="add-bar">
              <input
                value={newText}
                onChange={(e) => setNewText(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && addTask()} /* Enter submits */
                placeholder="Add a new task..."
              />

              {/* Time button with a small popover holding two time pickers */}
              <div className="pop-wrap">
                <button className="chip-btn" onClick={() => setTimeOpen((o) => !o)}>
                  <Clock size={14} />
                  {newFrom ? formatSlot(newTo ? `${newFrom}-${newTo}` : newFrom) : "Time"}
                </button>
                {timeOpen && (
                  <div className="popover">
                    <label>From <input type="time" value={newFrom} onChange={(e) => setNewFrom(e.target.value)} /></label>
                    <label>To <input type="time" value={newTo} onChange={(e) => setNewTo(e.target.value)} /></label>
                    <button className="pop-done" onClick={() => setTimeOpen(false)}>Done</button>
                  </div>
                )}
              </div>

              <button className="chip-btn" onClick={cyclePriority}>
                <Flag size={14} /> {newPriority ? cap(newPriority) : "Priority"}
              </button>

              <button className="submit-btn" onClick={addTask} aria-label="Add task">
                <ArrowUp size={16} />
              </button>
            </div>
          </div>

          {/* Loading / error messages */}
          {loading && <p className="status">Loading your tasks…</p>}
          {error && <p className="status error">{error}</p>}
          {actionError && <p className="status error">{actionError}</p>}

          {/* Two columns: Due Today | Completed */}
          {!loading && !error && (
            <div className="columns">
              {/* ---- Due Today ---- */}
              <div className="col">
                <div className="col-head">
                  <h2>Due Today</h2>
                  <span className="pill">{due.length} remaining</span>
                </div>
                {due.length === 0 && <p className="empty">Nothing left for today.</p>}
                {due.map((t) => (
                  <TaskCard
                    key={t.id}
                    task={t}
                    onToggle={toggleTask}
                    onDelete={deleteTask}
                    onOpen={setSelectedId}
                  />
                ))}
              </div>

              {/* ---- Completed ---- */}
              <div className="col completed-col">
                <div className="col-head">
                  <h2>Completed</h2>
                  <span className="count">{done.length} done</span>
                  <button className="link-btn" onClick={() => setHideCompleted((h) => !h)}>
                    {hideCompleted ? "Show" : "Hide"} {hideCompleted ? <Eye size={12} /> : <EyeOff size={12} />}
                  </button>
                </div>
                {!hideCompleted &&
                  done.map((t) => (
                    <TaskCard
                      key={t.id}
                      task={t}
                      onToggle={toggleTask}
                      onDelete={deleteTask}
                      onOpen={setSelectedId}
                    />
                  ))}
                {!hideCompleted && done.length === 0 && <p className="empty">No completed tasks yet.</p>}
              </div>
            </div>
          )}
        </section>
      </main>

      {/* Details popup (only rendered while a task is selected).
          key={selected.id} resets the popup's internal state when switching tasks. */}
      {selected && (
        <TaskModal
          key={selected.id}
          task={selected}
          onClose={() => setSelectedId(null)}
          onSave={saveEdit}
        />
      )}
    </div>
  );
}