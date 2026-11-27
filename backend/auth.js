// ---------------------------------------------------------------------------
// Auth + profile routes, and the requireAuth middleware.
//
//   POST /api/auth/signup        create account  -> { token, user }
//   POST /api/auth/login         check password  -> { token, user }
//   GET  /api/auth/me            current user (needs token)
//   PUT  /api/profile            save display name + birthday (needs token)
//   PUT  /api/profile/hobbies    save hobbies during onboarding (needs token)
//
// How login is remembered: on signup/login we create a random token, send it
// to the browser, and store only its SHA-256 hash in the "sessions" table.
// The browser sends it back on every request as "Authorization: Bearer <token>".
// ---------------------------------------------------------------------------

const express = require("express");
const crypto = require("crypto");
const db = require("./db");

const router = express.Router();

// Very simple "something@something.something" check
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

// Turns a password + salt into a hash (scrypt is built into Node)
function hashPassword(password, salt) {
  return crypto.scryptSync(password, salt, 64).toString("hex");
}

// SHA-256 of a string (used so raw tokens are never stored in the database)
const sha256 = (text) => crypto.createHash("sha256").update(text).digest("hex");

// Creates a new login session for a user and returns the raw token
function createSession(userId) {
  const token = crypto.randomBytes(32).toString("hex");
  db.prepare(
    "INSERT INTO sessions (token_hash, user_id, created_at) VALUES (?, ?, ?)"
  ).run(sha256(token), userId, new Date().toISOString());
  return token;
}

// Shape of the user object sent to the frontend (never includes password data)
function publicUser(row) {
  const hobbies = db
    .prepare("SELECT hobby FROM user_hobbies WHERE user_id = ? ORDER BY id")
    .all(row.id)
    .map((h) => h.hobby);
  return {
    id: row.id,
    email: row.email,
    fullName: row.full_name,
    displayName: row.display_name,
    birthday: row.birthday,
    onboardingComplete: !!row.onboarding_complete,
    hobbies,
  };
}

// Middleware: lets the request through only if it carries a valid token.
// On success it sets req.user to the user's database row.
function requireAuth(req, res, next) {
  const header = req.headers.authorization || "";
  const token = header.startsWith("Bearer ") ? header.slice(7) : "";
  if (!token) return res.status(401).json({ error: "Not logged in." });

  const user = db
    .prepare(
      `SELECT users.* FROM sessions
       JOIN users ON users.id = sessions.user_id
       WHERE sessions.token_hash = ?`
    )
    .get(sha256(token));
  if (!user) return res.status(401).json({ error: "Session expired. Please log in again." });

  req.user = user;
  req.tokenHash = sha256(token);
  next();
}

// ------------------------------- SIGN UP -----------------------------------
router.post("/auth/signup", (req, res) => {
  const fullName = String(req.body.fullName || "").trim();
  const email = String(req.body.email || "").trim().toLowerCase();
  const password = String(req.body.password || "");

  // Validate the three fields
  if (!fullName) return res.status(400).json({ error: "Please enter your name." });
  if (!EMAIL_RE.test(email)) return res.status(400).json({ error: "Please enter a valid email." });
  if (password.length < 8) return res.status(400).json({ error: "Password must be at least 8 characters." });

  // One account per email
  if (db.prepare("SELECT 1 FROM users WHERE email = ?").get(email)) {
    return res.status(409).json({ error: "An account with this email already exists." });
  }

  // Save the user (random salt + hash, never the plain password)
  const salt = crypto.randomBytes(16).toString("hex");
  const info = db
    .prepare(
      `INSERT INTO users (email, full_name, password_hash, password_salt, created_at)
       VALUES (?, ?, ?, ?, ?)`
    )
    .run(email, fullName, hashPassword(password, salt), salt, new Date().toISOString());

  const user = db.prepare("SELECT * FROM users WHERE id = ?").get(info.lastInsertRowid);
  res.status(201).json({ token: createSession(user.id), user: publicUser(user) });
});

// -------------------------------- LOG IN -----------------------------------
router.post("/auth/login", (req, res) => {
  const email = String(req.body.email || "").trim().toLowerCase();
  const password = String(req.body.password || "");

  const user = db.prepare("SELECT * FROM users WHERE email = ?").get(email);

  // Same message for "no such email" and "wrong password" (don't reveal which)
  const fail = () => res.status(401).json({ error: "Incorrect email or password." });
  if (!user) return fail();

  // Hash the typed password with the user's salt and compare with the stored hash
  const typed = Buffer.from(hashPassword(password, user.password_salt), "hex");
  const stored = Buffer.from(user.password_hash, "hex");
  if (typed.length !== stored.length || !crypto.timingSafeEqual(typed, stored)) return fail();

  res.json({ token: createSession(user.id), user: publicUser(user) });
});

// ---------------------------- CURRENT USER ---------------------------------
router.post("/auth/logout", requireAuth, (req, res) => {
  db.prepare("DELETE FROM sessions WHERE token_hash = ?").run(req.tokenHash);
  res.json({ ok: true });
});

router.get("/auth/me", requireAuth, (req, res) => {
  res.json({ user: publicUser(req.user) });
});

// ------------------------ ONBOARDING: NAME + BIRTHDAY ----------------------
router.put("/profile", requireAuth, (req, res) => {
  const displayName = String(req.body.displayName || "").trim();
  const birthday = String(req.body.birthday || "").trim(); // optional

  if (!displayName) return res.status(400).json({ error: "Please tell us what to call you." });

  // Birthday is optional, but if given it must look like YYYY-MM-DD
  if (birthday && !/^\d{4}-\d{2}-\d{2}$/.test(birthday)) {
    return res.status(400).json({ error: "Birthday is not a valid date." });
  }

  db.prepare("UPDATE users SET display_name = ?, birthday = ? WHERE id = ?").run(
    displayName,
    birthday || null, // empty -> NULL
    req.user.id
  );
  const user = db.prepare("SELECT * FROM users WHERE id = ?").get(req.user.id);
  res.json({ user: publicUser(user) });
});

// --------------------------- ONBOARDING: HOBBIES ---------------------------
router.put("/profile/hobbies", requireAuth, (req, res) => {
  if (!Array.isArray(req.body.hobbies)) {
    return res.status(400).json({ error: "hobbies must be a list." });
  }

  // Clean the list: trim, drop empties, drop case-insensitive duplicates
  const seen = new Set();
  const hobbies = [];
  for (const h of req.body.hobbies) {
    const name = String(h).trim();
    if (name && !seen.has(name.toLowerCase())) {
      seen.add(name.toLowerCase());
      hobbies.push(name);
    }
  }

  // Replace the user's hobbies in one transaction
  const save = db.transaction(() => {
    db.prepare("DELETE FROM user_hobbies WHERE user_id = ?").run(req.user.id);
    const insert = db.prepare("INSERT INTO user_hobbies (user_id, hobby) VALUES (?, ?)");
    for (const name of hobbies) insert.run(req.user.id, name);
  });
  save();

  const user = db.prepare("SELECT * FROM users WHERE id = ?").get(req.user.id);
  res.json({ user: publicUser(user) });
});

module.exports = { router, requireAuth, publicUser };