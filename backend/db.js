// ---------------------------------------------------------------------------
// SQLite database setup.
// Opens (or creates) the file backend/data/pause.db and makes sure the
// tables we need exist. Other files just do: const db = require("./db");
// ---------------------------------------------------------------------------

const Database = require("better-sqlite3"); // synchronous SQLite driver
const fs = require("fs");
const path = require("path");

// Make sure backend/data/ exists before SQLite tries to create a file in it
const DATA_DIR = path.join(__dirname, "data");
fs.mkdirSync(DATA_DIR, { recursive: true });

// The database file itself
const db = new Database(process.env.PAUSE_DB_PATH || path.join(DATA_DIR, "pause.db"));

db.pragma("journal_mode = WAL");  // safer / faster writes
db.pragma("foreign_keys = ON");   // enforce the REFERENCES links below

// "IF NOT EXISTS" means this is safe to run on every server start
db.exec(`
  -- One row per account
  CREATE TABLE IF NOT EXISTS users (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    email               TEXT NOT NULL UNIQUE,   -- stored lowercase
    full_name           TEXT NOT NULL,          -- from the sign up form
    password_hash       TEXT NOT NULL,          -- scrypt hash (never the real password)
    password_salt       TEXT NOT NULL,          -- random salt used for that hash
    display_name        TEXT,                   -- "What do we call you?" (onboarding)
    birthday            TEXT,                   -- "YYYY-MM-DD", optional
    onboarding_complete INTEGER NOT NULL DEFAULT 0, -- becomes 1 after the timetable step
    created_at          TEXT NOT NULL
  );

  -- One row per logged-in browser. Only a hash of the token is stored.
  CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
  );

  -- One row per hobby per user (a user can't have the same hobby twice)
  CREATE TABLE IF NOT EXISTS user_hobbies (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    hobby   TEXT NOT NULL COLLATE NOCASE,       -- NOCASE: "Chess" == "chess"
    UNIQUE (user_id, hobby)
  );
`);

module.exports = db;