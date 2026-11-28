const express = require("express");
const cors = require("cors");
const path = require("node:path");
const fs = require("node:fs");
const { spawn } = require("node:child_process");
const db = require("./db");
const { router: authRouter, requireAuth, publicUser } = require("./auth");

const app = express();
if (process.env.PAUSE_LOCAL_APP === "1") {
  app.use((req, res, next) => {
    if (req.hostname !== "127.0.0.1") return res.sendStatus(403);
    next();
  });
  app.get("/pause-health", (req, res) => res.type("text").send("Pause local app"));
} else {
  app.use(cors());
}
app.use(express.json({ limit: "15mb" }));
app.use("/api", authRouter);
app.get("/logo.png", (req, res) => {
  const developmentLogo = path.join(__dirname, "..", "frontend", "public", "logo.png");
  res.sendFile(fs.existsSync(developmentLogo) ? developmentLogo : path.join(frontendDist, "logo.png"));
});

const accountsDir = process.env.PAUSE_ACCOUNTS_DIR || path.join(__dirname, "data", "accounts");
const pending = new Map();

// A single queue per account protects JSON files and generation limits from concurrent requests.
function run(accountId, group, action, body = {}) {
  const execution = (pending.get(accountId) || Promise.resolve()).catch(() => {}).then(() =>
    new Promise((resolve, reject) => {
      const args = ["-B", "web_api.py", group, action];
      if (process.env.PAUSE_MOCK === "1") args.push("--mock");
      const child = spawn(process.env.PAUSE_PYTHON || "python", args, {
        cwd: __dirname,
        env: { ...process.env, PYTHONIOENCODING: "utf-8", SCHEDULER_DATA_DIR: path.resolve(accountsDir, String(accountId)) },
        timeout: 300_000,
      });
      let output = "";
      child.stdout.setEncoding("utf8").on("data", (chunk) => { output += chunk; });
      child.stderr.setEncoding("utf8").on("data", (chunk) => {
        if (process.env.PAUSE_DEBUG === "1") process.stderr.write(chunk);
      });
      child.on("error", reject);
      child.stdin.on("error", reject);
      child.on("close", (code) => {
        if (code !== 0) return reject(new Error("The planner process could not finish. Check the Python setup and try again."));
        try {
          const reply = JSON.parse(output);
          if (reply.error) {
            const error = new Error(reply.error);
            error.status = 400;
            return reject(error);
          }
          resolve(reply.data);
        } catch (error) {
          reject(error);
        }
      });
      child.stdin.end(JSON.stringify(body));
    })
  );
  pending.set(accountId, execution);
  const clear = () => { if (pending.get(accountId) === execution) pending.delete(accountId); };
  execution.then(clear, clear);
  return execution;
}

const route = (handler) => [requireAuth, async (req, res) => {
  try {
    res.json(await handler(req));
  } catch (error) {
    res.status(error.status || 500).json({ error: error.message });
  }
}];

const action = (group, method) => route((req) => run(req.user.id, group, method,
  { ...req.body, ...(req.params.id ? { id: req.params.id } : {}) }));

app.get("/api/settings", ...route(async (req) => ({
  ...await run(req.user.id, "profile", "get"),
  user: publicUser(req.user),
})));

app.put("/api/settings", ...route(async (req) => {
  const user = publicUser(req.user);
  const displayName = String(req.body.displayName ?? user.displayName ?? user.fullName).trim();
  const birthday = String(req.body.birthday ?? user.birthday ?? "");
  if (!displayName || (birthday && !/^\d{4}-\d{2}-\d{2}$/.test(birthday))) {
    throw Object.assign(new Error("Enter a name and a valid birthday."), { status: 400 });
  }
  const hobbies = Array.isArray(req.body.hobbies) ? req.body.hobbies : user.hobbies;
  const settings = await run(req.user.id, "profile", "save", { ...req.body, hobbies });
  db.transaction(() => {
    db.prepare("UPDATE users SET display_name = ?, birthday = ?, onboarding_complete = 1 WHERE id = ?")
      .run(displayName, birthday || null, req.user.id);
    db.prepare("DELETE FROM user_hobbies WHERE user_id = ?").run(req.user.id);
    const insert = db.prepare("INSERT OR IGNORE INTO user_hobbies (user_id, hobby) VALUES (?, ?)");
    for (const hobby of settings.hobbies) insert.run(req.user.id, hobby);
  })();
  return { ...settings, user: publicUser(db.prepare("SELECT * FROM users WHERE id = ?").get(req.user.id)) };
}));

app.get("/api/ai-budget", ...action("budget", "get"));

for (const group of ["schedule", "weekly"]) {
  app.get(`/api/${group}`, ...action(group, "get"));
  app.put(`/api/${group}`, ...action(group, "edit"));
  for (const operation of ["generate", "revise"]) {
    app.post(`/api/${group}/${operation}`, ...action(group, operation));
  }
}

app.get("/api/todos/today", ...action("todos", "get"));
app.post("/api/todos/today/generate", ...action("todos", "generate"));
app.post("/api/todos/today/refresh", ...action("todos", "refresh"));
app.get("/api/todos/today/items/:id/project", ...action("todos", "task_project"));
app.post("/api/todos/today/items", ...action("todos", "add"));
app.patch("/api/todos/today/items/:id", ...action("todos", "edit"));
app.delete("/api/todos/today/items/:id", ...action("todos", "delete"));

app.get("/api/projects", ...action("projects", "list"));
app.post("/api/projects", ...action("projects", "add"));
app.post("/api/projects/sync", ...action("projects", "sync"));
app.get("/api/projects/:id", ...route((req) => run(req.user.id, "projects", "get",
  { id: req.params.id, sample: req.query.sample === "1" })));
app.get("/api/projects/:id/attachments/:index", requireAuth, async (req, res) => {
  try {
    const file = await run(req.user.id, "projects", "attachment",
      { id: req.params.id, index: req.params.index, sample: req.query.sample === "1" });
    res.download(file.path, path.basename(file.name));
  } catch (error) {
    res.status(error.status || 500).json({ error: error.message });
  }
});
app.put("/api/projects/:id", ...action("projects", "edit"));
app.delete("/api/projects/:id", ...action("projects", "delete"));
app.put("/api/projects/:id/modules", ...action("projects", "modules"));
app.post("/api/projects/:id/generate", ...action("projects", "generate"));
app.post("/api/projects/:id/archive", ...action("projects", "archive"));

// Keep missing API endpoints out of the React Router fallback.
app.use("/api", (req, res) => res.status(404).json({ error: "API endpoint not found." }));

const frontendDist = path.join(__dirname, "..", "frontend", "dist");
const frontendIndex = path.join(frontendDist, "index.html");
app.use(express.static(frontendDist));
app.get("*", (req, res, next) => {
  if (path.extname(req.path) || req.path.startsWith("/assets/") ||
      !req.accepts("html") || !fs.existsSync(frontendIndex)) return next();
  res.sendFile(frontendIndex);
});

function refreshAccounts() {
  for (const { id } of db.prepare("SELECT id FROM users WHERE onboarding_complete = 1").all()) {
    const root = path.join(accountsDir, String(id));
    if (pending.has(id) || !(fs.existsSync(path.join(root, "schedule", "current.json")) ||
        fs.existsSync(path.join(root, "projects", "reference_queue")))) continue;
    run(id, "maintenance", "refresh").catch((error) => console.error("Planner refresh:", error.message));
  }
}

if (require.main === module) {
  const port = process.env.PORT || 5001;
  const host = process.env.PAUSE_LOCAL_APP === "1" ? "127.0.0.1" : undefined;
  app.listen(Number(port), host, () => console.log(`Pause running on http://localhost:${port}`));
  setInterval(refreshAccounts, 60_000).unref();
  refreshAccounts();
}
module.exports = app;
