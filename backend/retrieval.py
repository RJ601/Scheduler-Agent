"""
retrieval.py - the "Retrieval" section of the plan: read-only getters over the stored data.

Nothing here calls the LLM or changes anything. The UI (or CLI `show ...`) and the
agents' context builders both use these functions.
"""
from __future__ import annotations

from datetime import date, timedelta

from config import CFG
from core import clock, store
from core.memory import EpisodicMemory


def get_current_schedule():
    return store.read_json("schedule/current.json")


def get_template_schedule():
    """User's own uploaded template if any, otherwise the best-rated (>=4) schedule the user liked."""
    templates = [store.read_json(f"schedule/templates/{n}") for n in store.list_files("schedule/templates")]
    own = [t for t in templates if t["source"] == "user"]
    if own:
        return max(own, key=lambda t: t["saved_at"])
    liked = [t for t in templates if (t.get("rating") or 0) >= 4]
    return max(liked, key=lambda t: (t["rating"], t["saved_at"])) if liked else None


def get_week_plan(monday: date):
    return store.read_json(f"weekly_plans/{monday}.json")


def get_this_week_plan(today: date | None = None):
    return get_week_plan(clock.week_start(today or clock.today()))


def get_all_week_plans(today: date | None = None) -> dict:
    """Current week, next 3 weeks and previous 2 weeks (those that exist)."""
    monday = clock.week_start(today or clock.today())
    span = range(-CFG.plans_kept_before, CFG.plan_horizon_weeks)
    plans = {str(monday + timedelta(weeks=i)): get_week_plan(monday + timedelta(weeks=i)) for i in span}
    return {k: v for k, v in plans.items() if v}


def get_project_references() -> list:
    return store.read_json("projects/references.json", []) or []


def get_projects() -> dict:
    return store.read_json("projects/projects.json", {}) or {}


def get_current_projects() -> list:
    """Active projects, soonest deadline first (no deadline last); unplanned ones are marked so they get planned first."""
    active = [p for p in get_projects().values() if p["status"] != "completed" and not p.get("archived")]
    return sorted(active, key=lambda p: (p["deadline"] is None, p["deadline"] or "", p["added_on"]))


def get_project_plan(project_id: str):
    return store.read_json(f"projects/plans/{project_id}.json")


def get_current_project_plans() -> dict:
    return {p["id"]: get_project_plan(p["id"]) for p in get_current_projects() if p["status"] == "planned"}


def get_user_traits() -> dict:
    """self_reported = the user's settings, updates = dated life/timetable changes, learned = what the AI inferred."""
    t = store.read_json("traits.json", {}) or {}
    return {"self_reported": t.get("self_reported", {}), "updates": t.get("updates", []), "learned": t.get("learned", {})}


def active_updates(today: date | None = None) -> list:
    """Settings updates that still apply today (no end date, or end date not passed yet)."""
    day = str(today or clock.today())
    return [u for u in get_user_traits()["updates"] if not u.get("valid_until") or u["valid_until"] >= day]


def get_episodic(day=None) -> dict:
    return EpisodicMemory().read(day)


def get_todo(day=None):
    """
    Today's todo. The user may edit the JSON by hand, so missing fields are filled in here
    (the rest of the code can then rely on every item being complete).
    """
    todo = store.read_json(f"todos/{day or clock.today()}.json")
    if not todo:
        return todo
    n = max([int(t["id"][1:]) for t in todo["items"] if str(t.get("id", "")).startswith("T") and str(t["id"][1:]).isdigit()] + [0])
    for t in todo["items"]:
        if not t.get("id"):                      # hand-added item without an id -> next free T<number>
            n += 1
            t["id"] = f"T{n}"
        t.setdefault("details", "")
        t.setdefault("priority", "medium")
        t.setdefault("time_slot", "00:00-00:00")  # unknown time: counts as 0 hours, morning block
        t.setdefault("completed", False)
        t.setdefault("project_id", None)
        t.setdefault("module_id", None)
        t.setdefault("source", "user")
    return todo


# ---- "click" handlers from the plan: task -> details, slot -> details, deadline -> project plan ----
def get_todo_task(task_id: str, day=None):
    todo = get_todo(day)
    return next((t for t in (todo or {}).get("items", []) if t["id"] == task_id), None)


def get_plan_slot(slot_id: str):
    """Details of one weekly-plan task, incl. its project/module description when linked."""
    day = slot_id.split("@")[0]
    plan = get_week_plan(clock.week_start(date.fromisoformat(day)))
    entry = next((e for e in (plan or {}).get("days", {}).get(day, []) if e["slot_id"] == slot_id), None)
    if entry and entry.get("project_id"):
        pp = get_project_plan(entry["project_id"]) or {}
        entry = {**entry, "module": next((m for m in pp.get("modules", []) if m["id"] == entry["module_id"]), None)}
    return entry


def get_deadline_plan(project_id: str):
    """Clicking a deadline shows that project's plan."""
    return {"project": get_projects().get(project_id), "plan": get_project_plan(project_id)}


def get_reminders(include_completed: bool = False) -> list:
    """List reminders for demos, meetings, seminars."""
    from core import reminders
    return reminders.list_all(include_completed)


def get_timetable_courses(degree: str = "", semester: str = "") -> dict:
    """Read courses from any timetable file in data/ filtered by degree/semester (for frontend multi-select)."""
    from core import timetable
    path = timetable.find_timetable_file()
    if not path:
        return {}
    try:
        entries = timetable.parse_timetable(path)
        return timetable.filter_courses_by_degree_semester(entries, degree, semester)
    except Exception:
        return {}
