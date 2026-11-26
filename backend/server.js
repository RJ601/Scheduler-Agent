// ---------------------------------------------------------------------------
// Pause backend (Express)
// Routes:
//   GET    /api/todos/today            -> today's todos (deleted items hidden)
//   POST   /api/todos/today/items      -> add a user task   (source: "user_added")
//   PATCH  /api/todos/today/items/:id  -> edit a task       (edited_by_user + original_version)
//   DELETE /api/todos/today/items/:id  -> SOFT delete       (deleted: true, stays in file)
//   GET    /logo.png                   -> logo from the root folder
//
// Only the "items" array is ever changed. "original" (the AI's version) is
// never touched, so AI output and user changes can be compared later.
// ---------------------------------------------------------------------------

const express = require("express");
const cors = require("cors");
const fs = require("fs");
const path = require("path");

const app = express();
app.use(cors());
app.use(express.json()); // lets us read JSON request bodies (req.body)

// Auth + profile routes (see auth.js). requireAuth is used below to protect todos.
const { router: authRouter, requireAuth } = require("./auth");
app.use("/api", authRouter);

const PORT = 5001;

// Folder holding one JSON file per day, e.g. "2026-11-11.json"
const TODOS_DIR = path.join(__dirname, "data", "todos");

// Logo lives in the root folder (parent of backend/ and frontend/)
const LOGO_PATH = path.join(__dirname, "..", "header_logo-removebg.png");

// TEMPORARY: used when today's file doesn't exist yet.
// Note: while this fallback is active, add/edit/delete are written to THIS file.
const FALLBACK_DATE = "2026-11-11";

// Task fields the user is allowed to edit
const EDITABLE_FIELDS = ["details", "priority", "time_slot"];
const PRIORITIES = ["low", "medium", "high"];

// Today's date as "YYYY-MM-DD" in LOCAL time
function localDateString() {
  const d = new Date();
  const year = d.getFullYear();
  const month = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

// Finds the file we are working on (today's, or the fallback) and reads it.
// Returns both the file path (needed for saving) and the parsed data.
function loadDay() {
  let file = path.join(TODOS_DIR, `${localDateString()}.json`);
  if (!fs.existsSync(file)) {
    file = path.join(TODOS_DIR, `${FALLBACK_DATE}.json`);
  }
  const data = JSON.parse(fs.readFileSync(file, "utf8"));
  return { file, data };
}

// Saves the data back to disk. Writes to a temp file first and then renames it,
// so a crash mid-write can never leave a half-written (corrupt) JSON file.
function saveDay(file, data) {
  const tmp = file + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify(data, null, 2), "utf8");
  fs.renameSync(tmp, file);
}

// ------------------------------ GET (read) ---------------------------------
app.get("/api/todos/today", requireAuth, (req, res) => {
  try {
    const { data } = loadDay();
    // Soft-deleted items stay in the file but are never sent to the frontend
    res.json({ ...data, items: data.items.filter((i) => !i.deleted) });
  } catch {
    res.status(404).json({ error: "No todo file found." });
  }
});

// ------------------------------ POST (add) ---------------------------------
app.post("/api/todos/today/items", requireAuth, (req, res) => {
  try {
    const { details, priority, time_slot } = req.body;

    // Reject empty text
    if (typeof details !== "string" || !details.trim()) {
      return res.status(400).json({ error: "details is required." });
    }

    const { file, data } = loadDay();

    // New item uses the same shape as the AI-generated ones,
    // but is marked as added by the user.
    const item = {
      id: `U${Date.now()}`, // unique id; "U" = user-made
      details: details.trim(),
      priority: PRIORITIES.includes(priority) ? priority : "medium",
      time_slot: time_slot || null,
      plan_slot_id: null,
      completed: false,
      project_id: null,
      module_id: null,
      source: "user_added", // <- "added by user" marker
      added_at: new Date().toISOString(),
    };

    data.items.push(item);
    saveDay(file, data);
    res.status(201).json(item);
  } catch {
    res.status(500).json({ error: "Could not add task." });
  }
});

// ------------------------------ PATCH (edit) -------------------------------
app.patch("/api/todos/today/items/:id", requireAuth, (req, res) => {
  try {
    const { file, data } = loadDay();
    const item = data.items.find((i) => i.id === req.params.id && !i.deleted);
    if (!item) return res.status(404).json({ error: "Task not found." });

    // Work out which editable fields actually CHANGED
    const changes = {};
    for (const f of EDITABLE_FIELDS) {
      if (!(f in req.body)) continue;
      let value = req.body[f];
      if (f === "details") value = String(value).trim();
      if (f === "time_slot") value = value || null; // empty -> null
      if (f === "priority" && !PRIORITIES.includes(value)) continue; // ignore invalid
      if (f === "details" && !value) continue; // never allow empty text
      if (value !== (item[f] ?? null)) changes[f] = value;
    }

    // Nothing really changed -> don't mark as edited, don't touch the file
    if (Object.keys(changes).length === 0) return res.json(item);

    // On the FIRST edit only, save the version as it was before the user touched it.
    // Later edits never overwrite it, so it always holds the earliest version.
    if (!item.original_version) {
      item.original_version = {};
      for (const f of EDITABLE_FIELDS) item.original_version[f] = item[f] ?? null;
    }

    Object.assign(item, changes);       // apply the user's changes
    item.edited_by_user = true;         // <- "edited by user" marker
    item.edited_at = new Date().toISOString();

    saveDay(file, data);
    res.json(item);
  } catch {
    res.status(500).json({ error: "Could not edit task." });
  }
});

// ----------------------------- DELETE (soft) -------------------------------
app.delete("/api/todos/today/items/:id", requireAuth, (req, res) => {
  try {
    const { file, data } = loadDay();
    const item = data.items.find((i) => i.id === req.params.id);
    if (!item) return res.status(404).json({ error: "Task not found." });

    // NOT removed from the file, only marked as deleted
    item.deleted = true;
    item.deleted_at = new Date().toISOString();

    saveDay(file, data);
    res.json({ ok: true });
  } catch {
    res.status(500).json({ error: "Could not delete task." });
  }
});

// -------------------------------- Logo -------------------------------------
app.get("/logo.png", (req, res) => {
  res.sendFile(LOGO_PATH);
});

app.listen(PORT, () => {
  console.log(`Pause backend running on http://localhost:${PORT}`);
});