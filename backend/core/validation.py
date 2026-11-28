"""
validation.py - validators for LLM replies and tool arguments.

Every validator raises ValidationError with a message written for the LLM: the
message is fed straight back to it so it can correct itself.
"""
from __future__ import annotations

import re

from core.errors import ValidationError

PRIORITIES = {"high", "medium", "low"}
MODULE_TYPES = {"study", "work"}
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def to_min(hhmm: str) -> int:
    """'09:30' -> 570. Raises ValidationError on bad format."""
    if not isinstance(hhmm, str) or not _HHMM.match(hhmm):
        raise ValidationError(f"time '{hhmm}' must look like HH:MM (24h, e.g. 09:30)")
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def slot_minutes(start: str, end: str) -> int:
    """Duration of a same-day or overnight slot in minutes."""
    return (to_min(end) - to_min(start)) % (24 * 60)


def validate_agent_step(d) -> dict:
    """The protocol every agent reply must follow: {"action": "call_tool"|"close", ...}."""
    if not isinstance(d, dict):
        raise ValidationError("reply must be one JSON object")
    action = d.get("action")
    if action not in ("call_tool", "close"):
        raise ValidationError('"action" must be "call_tool" or "close"')
    if action == "call_tool":
        if not isinstance(d.get("tool"), str):
            raise ValidationError('"tool" (string) is required when action is "call_tool"')
        d.setdefault("args", {})
        if not isinstance(d["args"], dict):
            raise ValidationError('"args" must be a JSON object')
    return d


def validate_modules(modules) -> list[dict]:
    """Project-plan modules: title, hours, type, description, optional study_resources."""
    if not isinstance(modules, list) or not 1 <= len(modules) <= 25:
        raise ValidationError("modules must be a list of 1 to 25 items")
    out, seen = [], set()
    for i, m in enumerate(modules, 1):
        if not isinstance(m, dict):
            raise ValidationError(f"module {i} must be an object")
        title = m.get("title")
        hours = m.get("hours")
        if not isinstance(title, str) or not title.strip():
            raise ValidationError(f"module {i} needs a non-empty 'title'")
        if not isinstance(hours, (int, float)) or isinstance(hours, bool) or hours <= 0:
            raise ValidationError(f"module {i} ('{title}') needs numeric 'hours' > 0")
        mtype = m.get("type", "work")
        if mtype not in MODULE_TYPES:
            raise ValidationError(f"module {i} 'type' must be one of {sorted(MODULE_TYPES)}")
        resources = m.get("study_resources", [])
        if not isinstance(resources, list) or not all(isinstance(r, str) for r in resources):
            raise ValidationError(f"module {i} 'study_resources' must be a list of strings")
        mid = str(m.get("id") or f"m{i}")
        if mid in seen:
            raise ValidationError(f"duplicate module id '{mid}'")
        seen.add(mid)
        out.append({"id": mid, "title": title.strip(), "type": mtype, "hours": float(hours),
                    "description": str(m.get("description", "")), "study_resources": resources})
    return out


def validate_todo_items(items) -> list[dict]:
    """Todo items: details, priority, time_slot 'HH:MM-HH:MM', optional plan_slot_id."""
    if not isinstance(items, list) or len(items) > 20:
        raise ValidationError("items must be a list of at most 20 todo items")
    out = []
    for i, it in enumerate(items, 1):
        if not isinstance(it, dict):
            raise ValidationError(f"item {i} must be an object")
        details = it.get("details")
        if not isinstance(details, str) or not details.strip():
            raise ValidationError(f"item {i} needs non-empty 'details'")
        if it.get("priority") not in PRIORITIES:
            raise ValidationError(f"item {i} 'priority' must be one of {sorted(PRIORITIES)}")
        slot = it.get("time_slot", "")
        m = re.match(r"^(\d\d:\d\d)-(\d\d:\d\d)$", slot) if isinstance(slot, str) else None
        if not m or not slot_minutes(m.group(1), m.group(2)):
            raise ValidationError(f"item {i} 'time_slot' must be 'HH:MM-HH:MM' with distinct start and end times")
        out.append({"details": details.strip(), "priority": it["priority"], "time_slot": slot,
                    "plan_slot_id": it.get("plan_slot_id")})
    return out


def validate_str_list(name: str, value, max_len: int = 12) -> list[str]:
    if not isinstance(value, list) or len(value) > max_len or not all(isinstance(x, str) for x in value):
        raise ValidationError(f"'{name}' must be a list of at most {max_len} strings")
    return value
