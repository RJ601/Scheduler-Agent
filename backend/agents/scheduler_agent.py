"""
scheduler_agent.py - the SCHEDULER agent. Four kinds of action:

  create_schedule    generic weekly schedule (day / time slot / activity / kind)  -> Excel workbook
  create_weekly_plan 4-week plan: concrete task for every work slot
  create_todo        today's todo list from today's plan
  synthesis          weekly learning of the user's preferences / productivity patterns

Each ActionSpec declares: which tools the LLM may use, how to build its context,
how the CODE verifies the task is really done, and which files it depends on.
"""
from __future__ import annotations

import retrieval
from config import CFG
from core import schedule_io, store
from core.controller import ActionContext, ActionSpec
from core.errors import ValidationError
from agents.common import pace_multiplier, traits_brief


# ============================================================================ create_schedule
def _schedule_context(ctx: ActionContext) -> dict:
    template, current = retrieval.get_template_schedule(), retrieval.get_current_schedule()
    return {"days": schedule_io.DAYS, "user": traits_brief(),
            "template_slots": template["slots"] if template else None,
            "previous_slots": current["slots"] if (current and ctx.params.get("reschedule")) else None,
            "user_feedback": ctx.params.get("feedback", "")}


def _schedule_verify(ctx: ActionContext) -> tuple[bool, str]:
    
    sched = ctx.staging.read_json("schedule/current.json")
    if not sched or not ctx.staging.has("schedule/current.xlsx"):
        return False, "the schedule workbook was not created"
    try:
        slots = schedule_io.validate_slots(sched["slots"], require_misc=True)
    except ValidationError as e:
        return False, str(e)
    if not any(s["kind"] == "work" for s in slots):
        return False, "the schedule has no 'work' slots for projects"
    return True, "ok"


CREATE_SCHEDULE = ActionSpec(
    type="create_schedule", tools=["create_schedule_workbook"], prompt_name="schedule_prompt",
    build_context=_schedule_context, verify=_schedule_verify,
    depends_on=lambda ctx: ["schedule/current.json"])


# ============================================================================ create_weekly_plan
def _projects_for_plan() -> tuple[list, list]:
    progress = store.read_json("projects/progress.json", {}) or {}
    planned, unplanned = [], []
    for p in retrieval.get_current_projects():
        plan = retrieval.get_project_plan(p["id"]) or {}
        if plan.get("modules"):
            mods = [{"id": m["id"], "title": m["title"], "type": m["type"], "hours": m["hours"],
                     "hours_done": progress.get(p["id"], {}).get(m["id"], 0)} for m in plan["modules"]]
            planned.append({"id": p["id"], "title": p["title"], "deadline": p["deadline"], "modules": mods})
        else:
            unplanned.append({"id": p["id"], "title": p["title"], "deadline": p["deadline"]})
    return planned, unplanned


def _project_block_context(value, titles):
    if isinstance(value, list):
        return [_project_block_context(item, titles) for item in value]
    if not isinstance(value, dict):
        return value
    pid = value.get("project_id")
    if pid in titles:
        row = {key: item for key, item in value.items() if key not in ("module_id", "original_version")}
        if "task" in row:
            row.update(task=titles[pid], details="")
        elif "details" in row:
            row["details"] = titles[pid]
        return row
    return {key: _project_block_context(item, titles) for key, item in value.items()}


def _weekly_context(ctx: ActionContext) -> dict:
    schedule = retrieval.get_current_schedule()
    if ctx.params.get("project_blocks_only"):
        planned, unplanned = [], ctx.params.get("project_estimates", [])
    else:
        planned, unplanned = _projects_for_plan()
    previous = (retrieval.get_this_week_plan(ctx.plan_start) or {}).get("days") if ctx.params.get("reason") == "web_revision" else None
    review = ctx.params.get("todo_review")
    if ctx.params.get("project_blocks_only"):
        titles = {pid: project["title"] for pid, project in retrieval.get_projects().items()}
        previous = _project_block_context(previous, titles)
        review = _project_block_context(review, titles)
    return {"today": str(ctx.day), "reason": ctx.params.get("reason", "auto"),
            "work_slots": schedule_io.expand(schedule, ctx.plan_start, {"work"}),
            "projects": planned, "unplanned_projects": unplanned,
            "leftover_tasks": ctx.params.get("leftovers", []),
            "weeks": CFG.plan_horizon_weeks,
            "project_planning_on_request": bool(ctx.params.get("web_history")),
            "previous_plan": previous,
            "user_feedback": ctx.params.get("feedback", ""),
            "todo_review": review,
            "pace_multiplier": pace_multiplier(), "user": traits_brief()}


def _weekly_verify(ctx: ActionContext) -> tuple[bool, str]:
    weeks = [f"weekly_plans/{m}.json" for m in schedule_io.horizon_weeks(ctx.plan_start)]
    plans = [ctx.staging.read_json(w) for w in weeks]
    if not all(plans):
        return False, "the weekly plan was not saved for all weeks"
    concrete = sum(1 for pl in plans for day in pl["days"].values() for e in day if not e["generic"])
    planned, _ = _projects_for_plan() if not ctx.params.get("project_blocks_only") else ([], [])
    if any(p["deadline"] is None or p["deadline"] >= str(ctx.plan_start) for p in planned) and concrete == 0:
        return False, "no concrete tasks were assigned although there are planned projects"
    return True, "ok"


CREATE_WEEKLY_PLAN = ActionSpec(
    type="create_weekly_plan", tools=["create_weekly_plan_json", "call_planner"], prompt_name="weekly_plan_prompt",
    build_context=_weekly_context, verify=_weekly_verify,
    depends_on=lambda ctx: ["schedule/current.json", "projects/projects.json", "projects/plans"])


# ============================================================================ create_todo
def _today_entries(ctx: ActionContext) -> list:
    plan = retrieval.get_this_week_plan(ctx.day) or {"days": {}}
    return plan["days"].get(str(ctx.day), [])


def _todo_context(ctx: ActionContext) -> dict:
    entries = _today_entries(ctx)
    prev = retrieval.get_todo(ctx.day) or {}
    return {"today": str(ctx.day), "reason": ctx.params.get("reason", "daily"),
            "today_slots": [e for e in entries if e["kind"] == "work"],
            "misc_slots_today": [e for e in entries if e["kind"] == "misc"],   # the code adds todo items for these
            "fixed_today": [e for e in entries if e["kind"] not in ("work", "misc")],
            "already_completed": [t for t in prev.get("items", []) if t["completed"]],
            "leftover_tasks": ctx.params.get("leftovers", []), "user": traits_brief()}


def _todo_verify(ctx: ActionContext) -> tuple[bool, str]:
    todo = ctx.staging.read_json(f"todos/{ctx.day}.json")
    if not todo:
        return False, "the todo list was not saved"
    if any(not e["generic"] for e in _today_entries(ctx)) and not todo["items"]:
        return False, "today has planned work but the todo list is empty"
    return True, "ok"


CREATE_TODO = ActionSpec(
    type="create_todo", tools=["create_todo"], prompt_name="todo_prompt",
    build_context=_todo_context, verify=_todo_verify,
    depends_on=lambda ctx: ["weekly_plans"])


# ============================================================================ synthesis
def _synthesis_context(ctx: ActionContext) -> dict:
    return {"today": str(ctx.day), "week_summary": ctx.params["summary"],
            "new_project_references": ctx.params.get("new_project_references", []),
            "user": traits_brief(), "reference_candidates": ctx.params.get("reference_candidates", []),
            "stored_references": retrieval.get_project_references()}


def _synthesis_verify(ctx: ActionContext) -> tuple[bool, str]:
    traits = ctx.staging.read_json("traits.json")
    if not traits or traits.get("learned", {}).get("updated_on") != str(ctx.day):
        return False, "the learned traits were not saved"
    return True, "ok"


SYNTHESIS = ActionSpec(
    type="synthesis", tools=["update_user_traits", "save_project_reference"], prompt_name="synthesis_prompt",
    build_context=_synthesis_context, verify=_synthesis_verify,
    depends_on=lambda ctx: ["traits.json", "projects/references.json"])
