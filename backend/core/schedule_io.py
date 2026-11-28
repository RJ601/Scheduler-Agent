"""
schedule_io.py - everything about turning schedules into plans, with no LLM involved.

Design idea: the weekly SCHEDULE is generic (day + time + activity + kind).
kind = "fixed"  -> classes, family, meals, sleep: copied into the plan unchanged (generic)
kind = "work"   -> study/project block: the LLM decides WHAT to do in it (concrete)
kind = "misc"   -> exactly two 20-minute slots a week for small tasks (emails, GitHub, ...): never filled by the
                   weekly plan; the daily todo tells the user about them
kind = "free"   -> free time: hobby blocks get a specific hobby when available
So the LLM only fills "work" slots; code does all the copying, date maths and validation.
"""
from __future__ import annotations

import datetime as dt
import re
from datetime import date, timedelta

from config import CFG
from core import clock
from core.errors import ValidationError
from core.validation import slot_minutes, to_min

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DAY_NAMES = {"Mon": "Monday", "Tue": "Tuesday", "Wed": "Wednesday", "Thu": "Thursday",
             "Fri": "Friday", "Sat": "Saturday", "Sun": "Sunday"}   # sheet names in the workbook
KINDS = {"fixed", "work", "free", "misc"}
HOBBY_LABEL = "Hobbies / Relax"
MISC_COUNT = 2          # misc slots per week
MISC_MINUTES = 20       # length of each misc slot
MISC_MIN_DAY_GAP = 2    # the two misc slots must be at least this many weekdays apart (e.g. Tue and Fri)


# --------------------------------------------------------------------------- schedule slots
def validate_slots(slots, require_misc: bool = False, *, wrap_week: bool = True) -> list[dict]:
    """
    Normalise + validate the weekly schedule: known days, HH:MM, overnight allowed, no overlaps.
    require_misc=True (used for AI-generated schedules) also demands the two 20-minute misc slots.
    A schedule the user imports or edits by hand is NOT forced to contain them.
    """
    if not isinstance(slots, list) or not slots:
        raise ValidationError("slots must be a non-empty list")
    out = []
    for i, s in enumerate(slots, 1):
        if not isinstance(s, dict):
            raise ValidationError(f"slot {i} must be an object")
        if s.get("day") not in DAYS:
            raise ValidationError(f"slot {i}: 'day' must be one of {DAYS}")
        a, b = to_min(s.get("start")), to_min(s.get("end"))
        if b == a:
            raise ValidationError(f"slot {i}: start and end must be different")
        if not isinstance(s.get("activity"), str) or not s["activity"].strip():
            raise ValidationError(f"slot {i}: 'activity' is required")
        kind = s.get("kind", "fixed")
        if kind not in KINDS:
            raise ValidationError(f"slot {i}: 'kind' must be one of {sorted(KINDS)}")
        out.append({"day": s["day"], "start": s["start"], "end": s["end"],
                    "activity": s["activity"].strip(), "kind": kind})
    out.sort(key=lambda s: (DAYS.index(s["day"]), to_min(s["start"])))
    segments = []
    day_minutes = 24 * 60
    for slot in out:
        start = DAYS.index(slot["day"]) * day_minutes + to_min(slot["start"])
        end = start + slot_minutes(slot["start"], slot["end"])
        week_minutes = len(DAYS) * day_minutes
        segments.append((start, min(end, week_minutes) if wrap_week else end))
        if wrap_week and end > week_minutes:
            segments.append((0, end - week_minutes))
    segments.sort()
    for (_, end), (start, _) in zip(segments, segments[1:]):
        if start < end:
            raise ValidationError(f"Slots overlap on {DAYS[start // day_minutes]}.")
    if require_misc:
        _check_misc(out)
    return out


def _check_misc(slots: list[dict]) -> None:
    """Exactly MISC_COUNT misc slots, each MISC_MINUTES long, on days that are far enough apart."""
    misc = [s for s in slots if s["kind"] == "misc"]
    if len(misc) != MISC_COUNT:
        raise ValidationError(f"the schedule must contain exactly {MISC_COUNT} slots with kind 'misc' (found {len(misc)})")
    for s in misc:
        if slot_minutes(s["start"], s["end"]) != MISC_MINUTES:
            raise ValidationError(f"every 'misc' slot must be exactly {MISC_MINUTES} minutes (fix {s['day']} {s['start']}-{s['end']})")
    d1, d2 = sorted(DAYS.index(s["day"]) for s in misc)
    if d2 - d1 < MISC_MIN_DAY_GAP:
        raise ValidationError("the two 'misc' slots must be on different days with at least one day between them (e.g. Tue and Fri)")


def fmt_minutes(m: int) -> str:
    """90 -> '1 h 30 m', 20 -> '20 m', 120 -> '2 h'."""
    h, mm = divmod(int(m), 60)
    return " ".join(p for p in (f"{h} h" if h else "", f"{mm} m" if mm else "") if p) or "0 m"


# Pastel row colours by kind, shared by both workbooks.
_FILL = {"fixed": "D9E1F2", "work": "C6E0B4", "free": "FFF2CC", "misc": "F8CBAD"}


def write_workbook(slots: list[dict], path) -> None:
    """
    Schedule workbook: ONE SHEET PER WEEKDAY (Monday ... Sunday; days without slots are skipped).
    Each sheet is a plain table - one row per slot, no merged cells - so it is easy to read AND
    easy to edit by hand (read_workbook() reads the same layout back for `sync-schedule`):
        row 1 = day title, row 2 = headers, rows 3+ = Start | End | Activity | Duration | Type
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    wb.remove(wb.active)                                   # drop the default empty sheet
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for day in DAYS:
        day_slots = [s for s in slots if s["day"] == day]
        if not day_slots:
            continue
        ws = wb.create_sheet(DAY_NAMES[day])
        ws["A1"] = DAY_NAMES[day]
        ws["A1"].font = Font(bold=True, size=14)
        ws.append(["Start", "End", "Activity", "Duration", "Type"])        # becomes row 2
        for c in ws[2]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="44546A")
            c.alignment = Alignment(horizontal="center")
            c.border = border
        for s in day_slots:
            ws.append([s["start"], s["end"], s["activity"],
                       fmt_minutes(slot_minutes(s["start"], s["end"])), s["kind"].capitalize()])
            for c in ws[ws.max_row]:
                c.fill = PatternFill("solid", fgColor=_FILL[s["kind"]])
                c.border = border
                c.alignment = Alignment(vertical="center", horizontal="left" if c.column == 3 else "center")
        for col, width in zip("ABCDE", (9, 9, 52, 12, 10)):
            ws.column_dimensions[col].width = width
        ws.freeze_panes = "A3"                              # headers stay visible when scrolling
    wb.save(path)


def _cell_time(v) -> str:
    """
    Cell -> 'HH:MM'. Excel silently turns a typed '7:30' into a real time value, so accept
    time objects and short strings as well as the 'HH:MM' text we write.
    """
    if isinstance(v, (dt.time, dt.datetime)):
        return v.strftime("%H:%M")
    text = str(v).strip() if v is not None else ""
    m = re.match(r"^(\d{1,2}):(\d{2})(?::\d{2})?$", text)
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else text


def read_workbook(path) -> list[dict]:
    """Read the per-weekday sheets back into slots (used to detect manual edits made in Excel)."""
    from openpyxl import load_workbook

    by_name = {v: k for k, v in DAY_NAMES.items()}          # "Monday" -> "Mon"
    slots = []
    for ws in load_workbook(path, data_only=True).worksheets:
        day = by_name.get(ws.title)
        if not day:                                         # ignore any other sheet the user added
            continue
        for row in ws.iter_rows(min_row=3, values_only=True):
            if not row or not row[0]:                       # skip blank rows
                continue
            slots.append({"day": day, "start": _cell_time(row[0]), "end": _cell_time(row[1]),
                          "activity": row[2], "kind": str(row[4] or "fixed").strip().lower()})
    return validate_slots(slots)


def write_plan_workbook(plans: list[dict], projects: dict, path) -> None:
    """
    VIEW-ONLY Excel export of the weekly plan (the JSON files stay the source of truth; this is never read back).
    One sheet per week. Each day starts with a bold header row (with total planned work), followed by its slots:
    Time | Activity / task | Details | Project.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    if not plans:
        return
    wb = Workbook()
    wb.remove(wb.active)
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for n, plan in enumerate(sorted(plans, key=lambda p: p["week_start"]), 1):
        monday = date.fromisoformat(plan["week_start"])
        ws = wb.create_sheet(f"Week {n} ({monday:%d %b})")
        ws["A1"] = f"Week of {monday:%d %b %Y}"
        ws["A1"].font = Font(bold=True, size=14)
        ws.append(["Time", "Activity / task", "Details", "Project"])      # row 2
        for c in ws[2]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="44546A")
            c.border = border
        for day, entries in plan["days"].items():
            planned = sum(slot_minutes(e["start"], e["end"]) for e in entries if e["kind"] == "work" and not e["generic"])
            ws.append([f"{date.fromisoformat(day):%A %d %b}", "", "", f"Planned work: {fmt_minutes(planned)}" if planned else ""])
            for c in ws[ws.max_row]:
                c.font = Font(bold=True)
                c.fill = PatternFill("solid", fgColor="D9D9D9")
            for e in entries:
                title = (projects.get(e["project_id"]) or {}).get("title", "") if e["project_id"] else ""
                ws.append([f"{e['start']} - {e['end']}", e["task"], e["details"], title])
                # green = concrete planned work; grey = a work slot nothing was assigned to; others use their kind's colour
                if e["kind"] == "work":
                    colour = _FILL["work"] if not e["generic"] else "EDEDED"
                else:
                    colour = _FILL[e["kind"]]
                for c in ws[ws.max_row]:
                    c.fill = PatternFill("solid", fgColor=colour)
                    c.border = border
                    c.alignment = Alignment(vertical="top", wrap_text=True)
        for col, width in zip("ABCD", (16, 40, 70, 30)):
            ws.column_dimensions[col].width = width
        ws.freeze_panes = "A3"
    wb.save(path)
# --------------------------------------------------------------------------- dates -> slots
def horizon_weeks(today: date) -> list[date]:
    """Mondays of this week and the next (plan_horizon_weeks - 1) weeks."""
    first = clock.week_start(today)
    return [first + timedelta(weeks=i) for i in range(CFG.plan_horizon_weeks)]


def expand(schedule: dict, today: date, kinds: set[str] | None = None) -> list[dict]:
    """Concrete dated slots for the whole horizon, from `today` onwards, each with a unique slot_id."""
    out = []
    for monday in horizon_weeks(today):
        for s in schedule["slots"]:
            if kinds and s["kind"] not in kinds:
                continue
            d = monday + timedelta(days=DAYS.index(s["day"]))
            if d < today:
                continue
            hours = (slot_minutes(s["start"], s["end"])) / 60
            out.append({"slot_id": f"{d}@{s['start']}", "date": str(d), "day": s["day"], "start": s["start"],
                        "end": s["end"], "hours": round(hours, 2), "activity": s["activity"], "kind": s["kind"]})
    return sorted(out, key=lambda x: (x["date"], x["start"]))


def work_hours_per_week(schedule: dict) -> float:
    return round(sum((slot_minutes(s["start"], s["end"])) / 60 for s in schedule["slots"] if s["kind"] == "work"), 2)


def is_hobby_slot(slot: dict, hobbies: list[str]) -> bool:
    if slot["kind"] != "free":
        return False
    label = slot["activity"].strip().casefold()
    hobby_names = {h.casefold() for h in hobbies}
    generic_labels = {"hobby", "hobbies", "relax", "relaxation", "relaxation time", "rest"}
    return label in hobby_names or all(
        part.strip() in hobby_names | generic_labels for part in label.split("/")
    )


# --------------------------------------------------------------------------- weekly plan
def build_weekly_plans(schedule: dict, assignments: list, today: date, projects: dict,
                       plan_modules: dict, old_plans: dict, *, include_unplanned=False,
                       hobbies: list[str] | None = None) -> dict[str, dict]:
    """
    Merge the schedule (all slots) with the LLM's assignments (work slots only) into
    one JSON per week. Returns {"weekly_plans/<monday>.json": plan_dict}.
    plan_modules: {project_id: {module_id: module}}; old_plans: {monday_str: previous plan or None}.
    Raises ValidationError listing every problem so the LLM can fix them in one retry.
    """
    if not isinstance(assignments, list):
        raise ValidationError("assignments must be a list")
    all_slots = {s["slot_id"]: s for s in expand(schedule, today)}
    errors, by_slot = [], {}
    for i, a in enumerate(assignments, 1):
        sid = a.get("slot_id") if isinstance(a, dict) else None
        slot = all_slots.get(sid)
        if slot is None or slot["kind"] != "work":
            errors.append(f"assignment {i}: slot_id '{sid}' is not a work slot in the horizon")
            continue
        if sid in by_slot:
            errors.append(f"assignment {i}: slot '{sid}' assigned twice")
            continue
        pid, mid = a.get("project_id"), a.get("module_id")
        if pid is not None:
            proj = projects.get(pid)
            if not proj or proj.get("archived") or proj.get("status") == "completed":
                errors.append(f"assignment {i}: project '{pid}' is unavailable")
                continue
            modules = plan_modules.get(pid, {})
            if (modules and mid not in modules) or (not modules and mid is not None):
                errors.append(f"assignment {i}: module '{mid}' not in plan of '{pid}'")
                continue
            if proj.get("deadline") and slot["date"] > proj["deadline"]:
                errors.append(f"assignment {i}: slot {sid} is after the deadline {proj['deadline']} of '{pid}'")
                continue
        if not isinstance(a.get("task"), str) or not a["task"].strip():
            errors.append(f"assignment {i}: 'task' text is required")
            continue
        by_slot[sid] = a
    if errors:
        raise ValidationError("; ".join(errors[:8]))

    if include_unplanned:
        assigned = {item.get("project_id") for item in by_slot.values()}
        open_slots = [slot for slot in all_slots.values() if slot["kind"] == "work"
                      and not any(by_slot.get(slot["slot_id"], {}).get(k) for k in ("project_id", "carryover_id"))]
        # Use unassigned time first; never overwrite another project or a carryover.
        open_slots.sort(key=lambda slot: (slot["slot_id"] in by_slot, slot["slot_id"]))
        for pid, project in sorted(projects.items(), key=lambda pair: pair[1].get("deadline") or "9999"):
            if pid in assigned or plan_modules.get(pid) or project.get("archived") or project.get("status") == "completed":
                continue
            slot = next((room for room in open_slots if not project.get("deadline") or room["date"] <= project["deadline"]), None)
            if slot:
                open_slots.remove(slot)
                by_slot[slot["slot_id"]] = {"project_id": pid, "module_id": None, "task": project["title"], "details": ""}
    plans: dict[str, dict] = {}
    hobby_index = 0
    for monday in horizon_weeks(today):
        old = old_plans.get(str(monday))
        days: dict[str, list] = {}
        if old:  # keep the part of this week that is already in the past untouched
            days = {d: v for d, v in old["days"].items() if d < str(today)}
        for sid, slot in all_slots.items():
            if not (monday <= date.fromisoformat(slot["date"]) < monday + timedelta(days=7)):
                continue
            entry = {"slot_id": sid, "start": slot["start"], "end": slot["end"], "kind": slot["kind"],
                     "activity": slot["activity"], "task": slot["activity"], "details": "", "generic": True,
                     "project_id": None, "module_id": None}
            a = by_slot.get(sid)
            if a:
                pid, mid = a.get("project_id"), a.get("module_id")
                title = (plan_modules[pid][mid]["title"] if mid is not None and pid else
                         projects[pid]["title"] if pid else a["task"].strip())
                entry.update(task=title, details="" if pid and mid is None else str(a.get("details", "")),
                             generic=False, project_id=pid, module_id=mid)
            elif slot["kind"] == "work":
                entry["task"] = "Flexible work block (nothing assigned)"
            elif slot["kind"] == "misc":
                entry["task"] = f"{slot['activity']} (20-minute slot for small tasks)"
            elif hobbies and is_hobby_slot(slot, hobbies):
                entry["task"] = hobbies[hobby_index % len(hobbies)]
                hobby_index += 1
            days.setdefault(slot["date"], []).append(entry)
        for v in days.values():
            v.sort(key=lambda e: e["start"])
        plans[f"weekly_plans/{monday}.json"] = {
            "week_start": str(monday), "generated_at": clock.stamp(),
            "revision": (old or {}).get("revision", 0) + 1, "days": dict(sorted(days.items()))}
    return plans
