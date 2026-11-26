"""
planner_agent.py - the PLANNER agent: breaks one project into manageable modules.

Each module has: title, hours, type (study|work), description, study resources.
It personalises hours with the user's pace (from stored project references).
"""
from __future__ import annotations

from datetime import date

import retrieval
from core import attachments, schedule_io
from core.controller import ActionContext, ActionSpec
from core.errors import ValidationError
from core.validation import validate_modules
from agents.common import pace_multiplier, traits_brief


def _context(ctx: ActionContext) -> dict:
    pid = ctx.params["project_id"]
    project = retrieval.get_projects()[pid]
    schedule = retrieval.get_current_schedule()
    days_left = (date.fromisoformat(project["deadline"]) - ctx.day).days if project["deadline"] else None
    return {
        "today": str(ctx.day),
        "project": {"id": pid, "title": project["title"], "description": project["text"],
                    "deadline": project["deadline"], "days_until_deadline": days_left},
        "attachments": attachments.extract_all(project["attachments"]),
        "work_hours_per_week": schedule_io.work_hours_per_week(schedule) if schedule else None,
        "pace_multiplier": pace_multiplier(),
        "references": retrieval.get_project_references(),
        "user": traits_brief(),
    }


def _verify(ctx: ActionContext) -> tuple[bool, str]:
    pid = ctx.params["project_id"]
    plan = ctx.staging.read_json(f"projects/plans/{pid}.json")
    if not plan:
        return False, "no project plan was saved"
    try:
        validate_modules(plan["modules"])
    except ValidationError as e:
        return False, f"saved plan is invalid: {e}"
    if (ctx.staging.read_json("projects/projects.json") or {}).get(pid, {}).get("status") != "planned":
        return False, "project was not marked as planned"
    return True, "ok"


PLAN_PROJECT = ActionSpec(
    type="plan_project", tools=["add_project_plan"], prompt_name="plan_project_prompt",
    build_context=_context, verify=_verify,
    depends_on=lambda ctx: ["projects/projects.json", f"projects/plans/{ctx.params['project_id']}.json"])
