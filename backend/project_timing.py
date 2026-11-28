"""Estimate project effort and map opted-in modules to saved weekly work slots."""
from __future__ import annotations

import json
import math
from datetime import date, timedelta

import retrieval
from core import clock, store
from core.errors import ValidationError
from core.validation import to_min

ESTIMATE_FILE = "projects/estimates.json"


def _ask(app, task, instructions, context, validator, *, metered=True):
    return app.llm.generate_json(instructions + "\nCONTEXT_JSON: " + json.dumps(context),
                                 task=task, validator=validator, metered=metered)


def project_estimates(app):
    """Estimate all active projects in one request, reusing estimates for unchanged briefs."""
    schedule = retrieval.get_current_schedule() or {}
    projects = [{"id": p["id"], "title": p["title"], "summary": (p.get("text") or "")[:1600],
                 "deadline": p.get("deadline")} for p in retrieval.get_current_projects()]
    cache = store.read_json(ESTIMATE_FILE, {})
    missing = [p for p in projects if cache.get(p["id"], {}).get("brief") != p]
    if missing:
        ids = {p["id"] for p in missing}

        def validate(reply):
            estimates = reply.get("estimates") if isinstance(reply, dict) else None
            if not isinstance(estimates, list):
                raise ValidationError("Return an estimates list.")
            hours = {}
            for item in estimates:
                pid, effort = (item.get("project_id"), item.get("hours")) if isinstance(item, dict) else (None, None)
                if (not isinstance(pid, str) or pid not in ids or pid in hours or isinstance(effort, bool)
                        or not isinstance(effort, (int, float)) or not math.isfinite(effort) or effort <= 0):
                    raise ValidationError("Provide one positive number of hours per supplied project ID.")
                hours[pid] = effort
            if hours.keys() != ids:
                raise ValidationError("Include every supplied project.")
            return hours

        hours = _ask(app, "project_estimates",
                     "Estimate total work hours for each project using the briefs and recurring schedule. "
                     "Return JSON {estimates:[{project_id,hours}]} with positive hours.",
                     {"projects": missing, "schedule": schedule.get("slots", [])}, validate, metered=False)
        cache.update({p["id"]: {"brief": p, "hours": hours[p["id"]]} for p in missing})
        store.write_json(ESTIMATE_FILE, cache)
    estimates = []
    for project in projects:
        plan = retrieval.get_project_plan(project["id"]) or {}
        estimated = plan.get("total_hours") or cache[project["id"]]["hours"]
        estimates.append({**project, "estimated_hours": estimated})
    return estimates


def _clock_text(minutes):
    return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


def map_modules(app, day, project_id=None):
    """Use saved project blocks; preserve completed work and all other projects."""
    week = retrieval.get_this_week_plan(day)
    if not week:
        return False
    projects = {p["id"]: p for p in retrieval.get_current_projects()}
    modules, budgets = {}, {}
    progress = store.read_json("projects/progress.json", {})
    todo = retrieval.get_todo(day) or {}
    completed_slots = {item.get("plan_slot_id") for item in todo.get("items", []) if item.get("completed")}
    for pid, project in projects.items():
        if project_id is not None and pid != project_id:
            continue
        plan = retrieval.get_project_plan(pid) or {}
        if plan.get("created_by") != "ai" and not plan.get("ai_mapping_enabled"):
            continue
        modules[pid] = {m["id"]: m for m in plan.get("modules", [])}
        budgets[pid] = {mid: max(0, round((m["hours"] - progress.get(pid, {}).get(mid, 0)) * 60))
                        for mid, m in modules[pid].items()}
    slots = {}
    for target, entries in sorted(week["days"].items()):
        if target < str(day):
            continue
        for entry in entries:
            pid, mid = entry.get("project_id"), entry.get("module_id")
            if not budgets.get(pid) or entry.get("kind") != "work":
                continue
            start, end = to_min(entry["start"]), to_min(entry["end"])
            minutes = (end - start) % (24 * 60)
            if mid in budgets[pid]:
                budgets[pid][mid] = max(0, budgets[pid][mid] - minutes)
                continue
            deadline = projects[pid].get("deadline")
            start_date = entry.get("scheduled_date", target)
            end_date = str(date.fromisoformat(start_date) + timedelta(days=end < start and end != 0))
            if entry["slot_id"] not in completed_slots and minutes and (not deadline or end_date <= deadline):
                slots[entry["slot_id"]] = {"slot_id": entry["slot_id"], "project_id": pid,
                                            "day": start_date, "start": entry["start"], "end": entry["end"],
                                            "minutes": minutes}
    eligible = {pid for pid, budget in budgets.items() if any(budget.values())}
    slots = {sid: slot for sid, slot in slots.items() if slot["project_id"] in eligible}
    if not slots:
        return False

    def validate(reply):
        allocations = reply.get("allocations") if isinstance(reply, dict) else None
        if not isinstance(allocations, list):
            raise ValidationError("Return an allocations list.")
        remaining = {pid: budget.copy() for pid, budget in budgets.items()}
        room = {sid: slot["minutes"] for sid, slot in slots.items()}
        groups = {}
        for item in allocations:
            if not isinstance(item, dict):
                raise ValidationError("Allocation entries must be objects.")
            sid, mid, minutes = item.get("slot_id"), item.get("module_id"), item.get("minutes")
            if not isinstance(sid, str) or sid not in slots or not isinstance(mid, str):
                raise ValidationError("Use supplied slot and module IDs.")
            pid = slots[sid]["project_id"]
            if type(minutes) is not int or not 0 < minutes <= min(room[sid], remaining[pid].get(mid, 0)):
                raise ValidationError("Keep each module within its remaining minutes and its own project's slot capacity.")
            room[sid] -= minutes
            remaining[pid][mid] -= minutes
            groups.setdefault(sid, []).append((mid, minutes))
        return groups

    context = {"slots": list(slots.values()), "projects": [
        {"id": pid, "deadline": projects[pid].get("deadline"), "modules": [
            {"id": mid, "title": modules[pid][mid]["title"], "minutes": minutes}
            for mid, minutes in budgets[pid].items() if minutes]}
        for pid in sorted({slot["project_id"] for slot in slots.values()})]}
    choices = _ask(app, "module_mapping",
                   "Map modules in order to existing slots for their project before its deadline. Split work across "
                   "slots if necessary; include multiple allocations per slot when they fit. Preserve estimated "
                   "module minutes and leave work without room unscheduled. Return JSON "
                   "{allocations:[{slot_id,module_id,minutes}]} with positive integer minutes.",
                   context, validate)
    if not choices:
        return False
    days = {}
    for target, entries in week["days"].items():
        days[target] = []
        for entry in entries:
            parts = choices.get(entry["slot_id"])
            if not parts:
                days[target].append(entry)
                continue
            cursor = to_min(entry["start"])
            pid = entry["project_id"]
            block = {key: value for key, value in entry.items() if key != "repeat_id"}
            for mid, minutes in parts:
                module = modules[pid][mid]
                start = _clock_text(cursor)
                scheduled_date = str(date.fromisoformat(slots[entry["slot_id"]]["day"]) + timedelta(days=cursor // (24 * 60)))
                cursor += minutes
                days[target].append({**block, "slot_id": f"{scheduled_date}@{start}", "start": start,
                                     "scheduled_date": scheduled_date,
                                     "end": _clock_text(cursor), "task": module["title"],
                                     "details": module["description"], "module_id": mid})
            if cursor - to_min(entry["start"]) < slots[entry["slot_id"]]["minutes"]:
                start = _clock_text(cursor)
                scheduled_date = str(date.fromisoformat(slots[entry["slot_id"]]["day"]) + timedelta(days=cursor // (24 * 60)))
                days[target].append({**block, "slot_id": f"{scheduled_date}@{start}", "start": start,
                                     "scheduled_date": scheduled_date})
    path = f"weekly_plans/{clock.week_start(day)}.json"
    store.write_json(path, store.versioned(week, {**{k: v for k, v in week.items() if k not in ("history", "changes")},
                                                 "days": days}, "module_mapping"))
    return True


def module_slots(project_id, day):
    result = {}
    week = retrieval.get_this_week_plan(day) or {}
    for target, entries in week.get("days", {}).items():
        for entry in entries:
            if entry.get("project_id") == project_id and entry.get("module_id"):
                result.setdefault(entry["module_id"], []).append(
                    {"date": entry.get("scheduled_date", target), "start": entry["start"], "end": entry["end"]})
    return result
