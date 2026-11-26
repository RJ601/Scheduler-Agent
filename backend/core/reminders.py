"""
reminders.py - simple reminders module for demos, meetings, seminars, etc.
Stores reminders in data/reminders.json.
"""
from __future__ import annotations

import re

from core import clock, store
from core.errors import ValidationError

REL = "reminders.json"
_TIME_ONLY = re.compile(r"^([01]?\d|2[0-3]):[0-5]\d$")
_DATE_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T]([01]?\d|2[0-3]):[0-5]\d$")


def _normalize_time(val: str) -> str:
    val = (val or "").strip()
    if not val:
        raise ValidationError("Reminder time is required (e.g. '2026-11-15 14:00' or '14:00').")
    if _TIME_ONLY.match(val):
        h, m = val.split(":")
        return f"{clock.today()} {int(h):02d}:{m}"
    m = _DATE_TIME.match(val)
    if m:
        d = m.group(1)
        t = val[len(d) + 1:].strip()
        h, mn = t.split(":")
        return f"{d} {int(h):02d}:{mn}"
    raise ValidationError(f"Invalid time format '{val}'. Use 'YYYY-MM-DD HH:MM' or 'HH:MM'.")


def load_all() -> list[dict]:
    return store.read_json(REL, []) or []


def save_all(reminders: list[dict]) -> None:
    store.write_json(REL, reminders)


def add(title: str, remind_at: str, description: str = "") -> dict:
    if not isinstance(title, str) or not title.strip():
        raise ValidationError("Reminder title is required.")
    normalized_time = _normalize_time(remind_at)
    reminders = load_all()
    n = max([int(r["id"][1:]) for r in reminders if r.get("id", "").startswith("R") and r["id"][1:].isdigit()] + [0]) + 1
    item = {
        "id": f"R{n}",
        "title": title.strip(),
        "description": description.strip() if description else "",
        "remind_at": normalized_time,
        "status": "pending",
        "created_at": clock.stamp(),
    }
    reminders.append(item)
    save_all(reminders)
    return item


def list_all(include_completed: bool = False) -> list[dict]:
    items = load_all()
    if not include_completed:
        items = [r for r in items if r.get("status") != "completed"]
    return sorted(items, key=lambda r: r.get("remind_at", ""))


def mark_done(reminder_id: str) -> bool:
    items = load_all()
    for r in items:
        if r.get("id") == reminder_id:
            r["status"] = "completed"
            r["completed_at"] = clock.stamp()
            save_all(items)
            return True
    return False


def delete(reminder_id: str) -> bool:
    items = load_all()
    new_items = [r for r in items if r.get("id") != reminder_id]
    if len(new_items) == len(items):
        return False
    save_all(new_items)
    return True


def get(reminder_id: str) -> dict | None:
    for r in load_all():
        if r.get("id") == reminder_id:
            return r
    return None
