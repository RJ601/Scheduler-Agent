"""
Save the weekly schedule as an Excel workbook (one sheet per weekday).
slots = [{day: Mon..Sun, start: HH:MM, end: HH:MM, activity, kind: fixed|work|free|misc}];
must contain exactly 2 misc slots of 20 minutes
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from core import clock, schedule_io, store
from core.errors import ToolError, ToolValidationError, ValidationError
from core.validation import validate_modules, validate_str_list, validate_todo_items

_TYPES = {"list": list, "dict": dict, "str": str, "int": int, "number": (int, float), "bool": bool}


@dataclass
class Tool:
    name: str
    description: str
    params: dict                       # {"arg": ("list", True)}  -> (type name, required?)
    fn: Callable                       # fn(ctx, args) -> dict (JSON-able result)
    precondition: Optional[Callable] = None   # precondition(ctx, args) raises ToolValidationError
    refreshes_fingerprint: bool = False       # True if running it legitimately changes live data

    def signature(self) -> str:
        parts = [f"{n}: {t}{'' if req else ' (optional)'}" for n, (t, req) in self.params.items()]
        return f"{self.name}({', '.join(parts)}) - {self.description}"


REGISTRY: dict[str, Tool] = {}


def tool(name, description, params, precondition=None, refreshes_fingerprint=False):
    """Decorator that registers a function as a tool."""
    def wrap(fn):
        REGISTRY[name] = Tool(name, description, params, fn, precondition, refreshes_fingerprint)
        return fn
    return wrap


def check_args(t: Tool, args: dict) -> None:
    """Argument validation: no unknown args, required args present, types right."""
    unknown = set(args) - set(t.params)
    if unknown:
        raise ToolValidationError(f"unknown argument(s) {sorted(unknown)} for {t.name}")
    for name, (type_name, required) in t.params.items():
        if name not in args or args[name] is None:
            if required:
                raise ToolValidationError(f"missing required argument '{name}' for {t.name}")
            continue
        value = args[name]
        if not isinstance(value, _TYPES[type_name]) or (type_name in ("int", "number") and isinstance(value, bool)):
            raise ToolValidationError(f"argument '{name}' must be {type_name}")


def _wrap_validation(fn):
    """Turn ValidationError from validators into ToolValidationError so the LLM sees it as a tool failure."""
    def inner(ctx, args):
        try:
            return fn(ctx, args)
        except ValidationError as e:
            raise ToolValidationError(str(e))
    inner.__name__ = fn.__name__
    return inner


# ============================================================================ schedule
@tool("create_schedule_workbook",
      "Save the weekly schedule as an Excel workbook. slots = [{day: Mon..Sun, start: HH:MM, end: HH:MM, activity, kind: fixed|work|free}]",
      {"slots": ("list", True)})
@_wrap_validation
def create_schedule_workbook(ctx, args):
    slots = schedule_io.validate_slots(args["slots"], require_misc=True)
    hobbies = ctx.context["user"]["self_reported"].get("hobbies", [])
    for slot in slots:
        if schedule_io.is_hobby_slot(slot, hobbies):
            slot["activity"] = schedule_io.HOBBY_LABEL
    obj = {"version": 1, "source": ctx.params.get("source", "ai"), "created_at": clock.stamp(), "slots": slots}
    if ctx.params.get("web_history"):
        fixed = {(s["day"], s["start"], s["end"], s["activity"]) for s in slots if s["kind"] == "fixed"}
        user = ctx.context["user"]["self_reported"]
        for slot in [*user.get("courses", []), *user.get("job_slots", [])]:
            if (slot["day"], slot["start"], slot["end"], slot["name"]) not in fixed:
                raise ValidationError(f"Include {slot['name']} as a fixed block on {slot['day']} "
                                      f"from {slot['start']} to {slot['end']}.")
        metadata = {"revised_on": str(ctx.day)} if ctx.params.get("reschedule") else {}
        obj = store.versioned(ctx.read("schedule/current.json"), obj, obj["source"], **metadata)
    ctx.staging.write_json("schedule/current.json", obj)
    schedule_io.write_workbook(slots, ctx.staging.path("schedule/current.xlsx"))
    old = store.read_json("schedule/current.json")
    if old and not ctx.params.get("web_history"):  # keep the replaced schedule so the weekly synthesis can compare versions
        ctx.staging.write_json(f"schedule/history/{clock.now():%Y%m%d-%H%M%S}.json", old)
    return {"slots_saved": len(slots), "work_hours_per_week": schedule_io.work_hours_per_week({"slots": slots})}


# ============================================================================ weekly plan
def _weekly_precondition(ctx, args):
    if not ctx.read("schedule/current.json"):
        raise ToolValidationError("there is no schedule yet; a weekly plan needs one")


@tool("create_weekly_plan_json",
      "Save the 4-week plan. assignments = [{slot_id, project_id (or null), module_id (or null), task, details}] "
      "for WORK slots only; all other slots are copied automatically. Include optional carryover_id from leftover_tasks.",
      {"assignments": ("list", True)}, precondition=_weekly_precondition)
@_wrap_validation
def create_weekly_plan_json(ctx, args):
    schedule = ctx.read("schedule/current.json")
    projects = ctx.read("projects/projects.json", {}) or {}
    plan_modules = {}
    for pid in (() if ctx.params.get("project_blocks_only") else projects):
        plan = ctx.read(f"projects/plans/{pid}.json")
        if plan:
            plan_modules[pid] = {m["id"]: m for m in plan["modules"]}
    old = {str(m): store.read_json(f"weekly_plans/{m}.json") for m in schedule_io.horizon_weeks(ctx.plan_start)}
    files = schedule_io.build_weekly_plans(schedule, args["assignments"], ctx.plan_start, projects, plan_modules, old,
                                           include_unplanned=bool(ctx.params.get("web_history")),
                                           hobbies=ctx.context["user"]["self_reported"].get("hobbies", []))
    for rel, obj in files.items():
        if ctx.params.get("web_history"):
            carryover = {t["carryover_id"]: t for t in ctx.params.get("leftovers", [])}
            assigned = {a["carryover_id"] for a in args["assignments"] if a.get("carryover_id")}
            if assigned - carryover.keys():
                raise ValidationError("Use only carryover IDs from leftover_tasks.")
            obj["unscheduled"] = [task for uid, task in carryover.items() if uid not in assigned]
            previous = ctx.read(rel)
            reason = ctx.params["reason"]
            obj = store.versioned(previous, obj, reason,
                                  user_revision=reason == "web_revision" or bool((previous or {}).get("user_revision")))
        ctx.staging.write_json(rel, obj)
    return {"weeks_written": len(files), "assignments_saved": len(args["assignments"])}


# ============================================================================ todo
def _todo_precondition(ctx, args):
    plan = ctx.read(f"weekly_plans/{clock.week_start(ctx.day)}.json")
    if not plan or str(ctx.day) not in plan["days"]:
        raise ToolValidationError("there is no weekly plan for today yet")


@tool("create_todo",
      "Save today's todo list. items = [{details, priority: high|medium|low, time_slot: 'HH:MM-HH:MM', plan_slot_id (optional)}]",
      {"items": ("list", True)}, precondition=_todo_precondition)
@_wrap_validation
def create_todo(ctx, args):
    items = validate_todo_items(args["items"])
    plan = ctx.read(f"weekly_plans/{clock.week_start(ctx.day)}.json")
    slots = {e["slot_id"]: e for e in plan["days"][str(ctx.day)]}
    prev = store.read_json(f"todos/{ctx.day}.json") or {}
    kept = [t for t in prev.get("items", []) if t.get("completed") or
            (ctx.params.get("web_history") and (t.get("source") == "user_added" or t.get("deleted")))]
    existing_slots = {t.get("plan_slot_id") for t in kept if t.get("plan_slot_id")}
    web_history = ctx.params.get("web_history")
    if web_history:
        # The planner can elaborate work, while the weekly plan owns the timing and routine labels.
        items = [item for item in items if item.get("plan_slot_id") is None
                 or slots.get(item["plan_slot_id"], {}).get("kind") == "work"]
        represented = {item.get("plan_slot_id") for item in items} | existing_slots
        items.extend({"details": entry["task"], "priority": "medium",
                      "time_slot": f"{entry['start']}-{entry['end']}", "plan_slot_id": uid}
                     for uid, entry in slots.items() if entry["kind"] != "misc" and uid not in represented)
    n = max([int(t["id"][1:]) for t in kept if t["id"][1:].isdigit() and t["id"].startswith("T")] + [0])
    new = []
    for it in items:
        if it.get("plan_slot_id") in existing_slots:
            continue
        link = slots.get(it["plan_slot_id"]) or {}
        source = "generated"
        if web_history and link:
            it = {**it, "time_slot": f"{link['start']}-{link['end']}"}
            if link["kind"] in ("fixed", "free"):
                it.update(details=link["task"], priority="low")
                source = "schedule_slot"
            elif link.get("project_id"):
                it["details"] = link["task"]
            existing_slots.add(it["plan_slot_id"])
        n += 1
        new.append({"id": f"T{n}", **it, "completed": False,
                    "project_id": link.get("project_id"), "module_id": link.get("module_id"), "source": source})
    # The weekly plan never fills misc slots, so add one todo item per misc slot today,
    # telling the user they have a 20-minute slot for small tasks. Skip it if a finished one was kept above.
    done_slots = {t.get("plan_slot_id") for t in kept}
    for e in plan["days"][str(ctx.day)]:
        if e["kind"] == "misc" and e["slot_id"] not in done_slots:
            n += 1
            new.append({"id": f"T{n}", "details": "You have a 20-minute slot for small tasks today (emails, GitHub updates, "
                        "quick follow-ups). Add the specific tasks you want to do in it.", "priority": "low",
                        "time_slot": f"{e['start']}-{e['end']}", "plan_slot_id": e["slot_id"], "completed": False,
                        "project_id": None, "module_id": None, "source": "misc_slot"})
    merged = sorted(kept + new, key=lambda t: t.get("time_slot") or "")
    ctx.staging.write_json(f"todos/{ctx.day}.json", {
        "date": str(ctx.day), "revision": prev.get("revision", 0) + 1, "generated_at": clock.stamp(),
        "original": [dict(t) for t in (new if ctx.params.get("web_history") else merged)], "items": merged})
    return {"tasks_saved": len(merged), "kept_completed": len(kept)}


# ============================================================================ planner
def _planner_precondition(ctx, args):
    if args["project_id"] not in (ctx.read("projects/projects.json", {}) or {}):
        raise ToolValidationError(f"project '{args['project_id']}' does not exist")


@tool("call_planner",
      "Ask the planner agent to break a project into modules (use only for urgent UNPLANNED projects).",
      {"project_id": ("str", True)}, precondition=_planner_precondition, refreshes_fingerprint=True)
def call_planner(ctx, args):
    project = ctx.read("projects/projects.json", {}).get(args["project_id"], {})
    if ctx.params.get("web_history") or project.get("source") == "gcr":
        raise ToolError("Project modules are only generated when explicitly requested.")
    result = ctx.services["plan_project"](args["project_id"])  # nested action with its own loop limits
    if not result.ok:
        raise ToolError(f"planner did not finish: {result.message}")
    return {"planned": args["project_id"]}


@tool("add_project_plan",
      "Save the project plan. modules = [{title, hours, type: study|work, description, study_resources: [str]}]",
      {"project_id": ("str", True), "modules": ("list", True)}, precondition=_planner_precondition)
@_wrap_validation
def add_project_plan(ctx, args):
    pid = args["project_id"]
    if pid != ctx.params["project_id"]:
        raise ToolValidationError(f"this action plans '{ctx.params['project_id']}', not '{pid}'")
    modules = validate_modules(args["modules"])
    total = round(sum(m["hours"] for m in modules), 2)
    ctx.staging.write_json(f"projects/plans/{pid}.json", {
        "project_id": pid, "created_at": clock.stamp(), "created_by": ctx.params.get("mode", "ai"),
        "total_hours": total, "modules": modules})
    projects = ctx.read("projects/projects.json", {})
    projects[pid]["status"] = "planned"
    projects[pid]["planned_on"] = str(ctx.day)
    ctx.staging.write_json("projects/projects.json", projects)
    return {"modules": len(modules), "total_hours": total}


# ============================================================================ synthesis
@tool("update_user_traits",
      "Save learned user traits. preferences, productivity_patterns, traits = lists of short strings (merge with the previous ones you were given).",
      {"preferences": ("list", True), "productivity_patterns": ("list", True), "traits": ("list", True),
       "project_work_style": ("list", False)})
@_wrap_validation
def update_user_traits(ctx, args):
    traits = ctx.read("traits.json", {"self_reported": {}, "learned": {}})
    previous_style = traits.get("learned", {}).get("project_work_style", [])
    if ctx.params.get("new_project_references") and "project_work_style" not in args:
        raise ToolValidationError("Include project_work_style, using an empty list if there are no supported new observations.")
    added = validate_str_list("project_work_style", args.get("project_work_style", [])) if ctx.params.get("new_project_references") else []
    traits["learned"] = {k: validate_str_list(k, args[k]) for k in ("preferences", "productivity_patterns", "traits")}
    traits["learned"]["project_work_style"] = list(dict.fromkeys([*previous_style, *added]))
    traits["learned"]["updated_on"] = str(ctx.day)
    ctx.staging.write_json("traits.json", traits)
    return {"saved": True}


@tool("save_project_reference",
      "Keep a finished project's plan as a pace reference (max 3). If 3 are stored, give replace_project_id.",
      {"project_id": ("str", True), "reason": ("str", True), "replace_project_id": ("str", False)})
@_wrap_validation
def save_project_reference(ctx, args):
    from config import CFG
    if CFG.daily_ai_action_budget is not None:
        raise ToolValidationError("Reference selection happens after project deletion consent.")
    pid = args["project_id"]
    plan = ctx.read(f"projects/plans/{pid}.json")
    log = (store.read_json("projects/time_log.json", {}) or {}).get(pid)
    if not plan or not log or log["hours"] <= 0:
        raise ToolValidationError(f"'{pid}' has no plan or no tracked work time, so it cannot be a pace reference")
    refs = ctx.read("projects/references.json", []) or []
    refs = [r for r in refs if r["project_id"] != pid]
    if len(refs) >= CFG.max_references:
        rep = args.get("replace_project_id")
        if rep not in [r["project_id"] for r in refs]:
            raise ToolValidationError(f"{CFG.max_references} references already stored "
                                      f"({[r['project_id'] for r in refs]}); pass replace_project_id")
        refs = [r for r in refs if r["project_id"] != rep]
    title = (ctx.read("projects/projects.json", {}) or {}).get(pid, {}).get("title", pid)
    refs.append({"project_id": pid, "title": title, "planned_hours": plan["total_hours"],
                 "actual_hours": log["hours"], "actual_days": len(log["dates"]),
                 "saved_at": clock.stamp(), "reason": args["reason"]})
    ctx.staging.write_json("projects/references.json", refs)
    return {"references": len(refs)}
