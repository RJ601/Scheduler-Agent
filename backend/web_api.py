"""Authenticated web operations. Express supplies the account-specific data directory."""
import base64
import json
import shutil
import sys
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path, PureWindowsPath
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

import project_timing
import retrieval
from agents.scheduler_agent import CREATE_SCHEDULE, CREATE_WEEKLY_PLAN, SYNTHESIS
from config import CFG, ROOT
from core import clock, schedule_io, store
from core.controller import ActionResult
from core.errors import AllFallbacksExhausted, LimitReached, ValidationError
from core.limits import Limits, RESET_NOTE
from core.llm_client import MockLLM
from core.validation import to_min, validate_modules
from orchestrator import App, _hours

CFG.daily_ai_action_budget = 6
CFG.max_references = 5
CFG.plan_horizon_weeks = 1
CFG.weekly_plan_caps.update(web_generate=1, web_revision=1, web_rollover=1)
CFG.token_file = CFG.data_dir / "classroom-token.json"


def require(condition, message):
    if not condition:
        raise ValidationError(message)


def result(outcome):
    require(outcome.ok, outcome.message)


def sample(rel):
    return json.loads((ROOT / "data" / rel).read_text(encoding="utf-8-sig"))


def week_file(day):
    return f"weekly_plans/{clock.week_start(day)}.json"


def effective_day(timestamp=None):
    refresh = retrieval.get_user_traits()["self_reported"].get("refreshTime", "00:00")
    local = timestamp or clock.now()
    return local.date() - timedelta(days=local.strftime("%H:%M") < refresh)


def review_due_at(day, now):
    refresh = retrieval.get_user_traits()["self_reported"].get("refreshTime", "00:00")
    return datetime.combine(day, datetime.strptime(refresh, "%H:%M").time(), tzinfo=now.tzinfo) + timedelta(hours=1)


def profile(app, body):
    slots = body.get("slots", [])
    require(isinstance(slots, list) and all(isinstance(s, dict) and s.get("type") in ("course", "job") for s in slots),
            "Enter a list of course or work slots.")
    expanded = []
    for slot in slots:
        days = slot.get("repeat_days") if slot.get("recurring") else [slot.get("day")]
        require(isinstance(days, list) and days and all(day in schedule_io.DAYS for day in days)
                and len(days) == len(set(days)), "Select the days this slot repeats.")
        expanded.extend({**slot, "day": day} for day in days)
    normalized = schedule_io.validate_slots([
        {"day": s.get("day"), "start": s.get("start"), "end": s.get("end"),
         "activity": s.get("name"), "kind": "fixed"} for s in expanded
    ]) if expanded else []
    refresh = body.get("refreshTime", "00:00")
    to_min(refresh)
    job_times = {(s["day"], s["start"]) for s in expanded if s["type"] == "job"}
    commitments = [{"name": s["activity"], "day": s["day"], "start": s["start"], "end": s["end"]}
                   for s in normalized]
    settings = {
        "slots": slots, "refreshTime": refresh,
        "constraints": str(body.get("constraints", "")),
        "preferences": str(body.get("preferences", "")),
        "hobbies": [str(h).strip() for h in body.get("hobbies", []) if str(h).strip()],
        "courses": [s for s in commitments if (s["day"], s["start"]) not in job_times],
        "job_slots": [s for s in commitments if (s["day"], s["start"]) in job_times],
    }
    app.signup(settings)
    return settings


def slot_edit_history(before, pairs, key):
    """Compare submitted rows by their original identity, even if their times moved."""
    prior = {key(slot): slot for slot in before}
    changes = {"added": [], "deleted": [], "edited": []}
    for original_id, after in pairs:
        old = prior.pop(original_id, None)
        if old is None:
            changes["added"].append(after)
        elif old != after:
            changes["edited"].append({"before": old, "after": after})
    changes["deleted"] = list(prior.values())
    return changes


def template_schedule():
    return {**sample("schedule/current.json"), "source": "sample", "saved_at": clock.stamp()}


def template_week(day):
    plan = sample("weekly_plans/2026-11-09.json")
    start = clock.week_start(day)
    offset = start - date.fromisoformat(plan["week_start"])
    days = {}
    for original_day, entries in plan["days"].items():
        current_day = str(date.fromisoformat(original_day) + offset)
        days[current_day] = [{**entry, "slot_id": f"{current_day}@{entry['start']}",
                             "project_id": None, "module_id": None} for entry in entries]
    return {**plan, "week_start": str(start), "days": days, "source": "sample", "saved_at": clock.stamp()}


def schedule_key(slot):
    return f"{slot['day']}@{slot['start']}"


def schedule(app, method, body):
    rel = "schedule/current.json"
    old = store.read_json(rel)
    if method == "get":
        return {"data": old or template_schedule(), "sample": old is None,
                "canRevise": bool(old) and remaining_ai_actions() > 0}
    if method == "edit":
        baseline = old or template_schedule()
        rows = body["slots"]
        slots = schedule_io.validate_slots(rows) if rows else []
        repeat_ids = {schedule_key(row): row["repeat_id"] for row in rows if row.get("repeat_id")}
        for row in slots:
            if schedule_key(row) in repeat_ids:
                row["repeat_id"] = repeat_ids[schedule_key(row)]
        identities = {schedule_key(row): row.get("original_id", schedule_key(row)) for row in rows}
        changes = slot_edit_history(baseline["slots"],
                                    [(identities[schedule_key(row)], row) for row in slots], schedule_key)
        workbook = store.data_path("schedule/current.xlsx")
        workbook.parent.mkdir(parents=True, exist_ok=True)
        schedule_io.write_workbook(slots, workbook)
        new = {k: v for k, v in baseline.items() if k not in ("history", "changes")}
        store.write_json(rel, store.versioned(baseline, {**new, "slots": slots}, "edit", changes=changes))
        return schedule(app, "get", {})
    revise = method == "revise"
    require(bool(old) == revise, "Generate your schedule first." if revise else "Your schedule already exists.")
    with user_ai_action():
        result(app._run("schedule", CREATE_SCHEDULE, {
            "source": "revision" if revise else "generated", "reschedule": revise,
            "feedback": str(body.get("feedback", "")), "web_history": True,
        }))
    return schedule(app, "get", {})


def weekly(app, method, body):
    day = effective_day()
    rel = week_file(day)
    old = store.read_json(rel)
    if method == "get":
        return {"data": old or template_week(day), "sample": old is None,
                "canRevise": bool(old) and remaining_ai_actions() > 0}
    if method == "edit":
        baseline = old or template_week(day)
        require(body.get("week_start", baseline["week_start"]) == baseline["week_start"],
                "The week changed. Reload the weekly plan and try again.")
        start = date.fromisoformat(baseline["week_start"])
        entries = {row["slot_id"]: row for rows in baseline["days"].values() for row in rows}
        pairs, validation = [], []
        days = {str(start + timedelta(days=i)): [] for i in range(7)}
        submitted = body["entries"]
        if old and "week_start" not in body:
            changes_by_id = {row["slot_id"]: row for row in submitted}
            require(changes_by_id.keys() <= entries.keys(), "That plan entry no longer exists.")
            submitted = [{**row, **changes_by_id.get(uid, {})} for uid, row in entries.items()]
        for row in submitted:
            original_id = row.get("original_id", row.get("slot_id"))
            previous = entries.get(original_id, {})
            target = row.get("day") or original_id.split("@")[0]
            require(target in days, "Choose a date in this week.")
            begins, ends = row.get("start", previous.get("start")), row.get("end", previous.get("end"))
            kind = row.get("kind", previous.get("kind", "work"))
            task = str(row.get("task", "")).strip()
            details = str(row.get("details", "")).strip()
            validation.append({"day": schedule_io.DAYS[(date.fromisoformat(target) - start).days],
                               "start": begins, "end": ends, "activity": task, "kind": kind})
            entry = {**previous, "slot_id": f"{target}@{begins}", "start": begins, "end": ends,
                     "kind": kind, "task": task, "details": details}
            if row.get("repeat_id"):
                entry["repeat_id"] = row["repeat_id"]
            elif "repeat_id" in row:
                entry.pop("repeat_id", None)
            if entry != previous:
                if any(entry.get(key) != previous.get(key) for key in ("slot_id", "start", "end")):
                    entry.pop("scheduled_date", None)
                entry.update(activity=previous.get("activity", task), generic=False, modified_by_user=True)
                if kind != "work" or (previous and task != previous.get("task")):
                    entry.update(project_id=None, module_id=None)
                else:
                    entry.setdefault("project_id", None)
                    entry.setdefault("module_id", None)
            days[target].append(entry)
            pairs.append((original_id, entry))
        if validation:
            schedule_io.validate_slots(validation, wrap_week=False)
        for rows in days.values():
            rows.sort(key=lambda row: row["start"])
        changes = slot_edit_history(entries.values(), pairs, lambda row: row["slot_id"])
        new = {k: v for k, v in baseline.items() if k not in ("history", "changes")}
        store.write_json(rel, store.versioned(baseline, {**new, "days": days}, "edit", changes=changes))
    else:
        require(retrieval.get_current_schedule(), "Save or generate a schedule first.")
        revise = method == "revise"
        require(bool(old) == revise, "Generate your plan first." if revise else "Your weekly plan already exists.")
        reason = "web_revision" if revise else "web_generate"
        with user_ai_action():
            result(make_plan(app, reason, day, (old or {}).get("unscheduled"), feedback=str(body.get("feedback", ""))))
        app._set_state(web_weekly_enabled=True)
    return weekly(app, "get", {})


def make_plan(app, reason, day, leftovers=None, feedback="", todo_review=None):
    try:
        estimated = project_timing.project_estimates(app)
    except (AllFallbacksExhausted, LimitReached) as error:
        return ActionResult(False, "blocked", str(error))
    carryover = []
    seen = set()
    project_titles = {project["id"]: project["title"] for project in estimated}
    for task in leftovers or []:
        if task.get("project_id") in project_titles:
            task = {**task, "module_id": None, "details": project_titles[task["project_id"]]}
        key = (task.get("project_id"), task.get("module_id"), task["details"].strip().casefold())
        if key not in seen:
            carryover.append({**task, "carryover_id": f"carry-{len(carryover) + 1}"})
            seen.add(key)
    outcome = app._run("weekly_plan", CREATE_WEEKLY_PLAN, {
        "plan_from": str(day), "reason": reason, "leftovers": carryover,
        "feedback": feedback, "web_history": True, "todo_review": todo_review,
        "project_blocks_only": True, "project_estimates": estimated,
    }, reason)
    if outcome.ok:
        try:
            project_timing.map_modules(app, day)
        except (AllFallbacksExhausted, LimitReached):
            outcome.message += " Module mapping is pending."
    return outcome


def todos(app, method, body):
    day = effective_day()
    if method == "task_project":
        todo = store.read_json(f"todos/{day}.json") or {}
        task = next((item for item in todo.get("items", []) if item["id"] == body.get("id") and not item.get("deleted")), None)
        project = retrieval.get_projects().get(task.get("project_id")) if task else None
        if not project:
            return None
        pid = project["id"]
        plan = retrieval.get_project_plan(pid) or {}
        module = next((m for m in plan.get("modules", []) if m["id"] == task.get("module_id")), None)
        files = project_attachments(project, CFG.data_dir)
        return {"id": pid, "title": project["title"], "details": project.get("text", ""), "deadline": project["deadline"],
                "module": module, "attachments": [{"index": i, "name": f["name"]} for i, f in enumerate(files)]}
    rel = f"todos/{day}.json"
    data = store.read_json(rel)
    data = data or {"date": str(day), "original": [], "items": []}
    entries = (retrieval.get_this_week_plan(day) or {}).get("days", {}).get(str(day))
    showing_sample = not data.get("generated_at") and not data["items"]
    overrides = data.get("sample_overrides", {})
    examples = ([{**task, **overrides.get(task["id"], {}), "sample": True}
                 for task in sample("todos/2026-11-11.json")["items"]] if showing_sample else [])
    if method == "get":
        return {**data, "date": str(day),
                "sample": any(not task.get("deleted") for task in examples),
                "items": [task for task in [*examples, *data["items"]] if not task.get("deleted")]}
    if method in ("generate", "refresh"):
        require(entries is not None, "Generate a weekly plan covering this day first.")
        make_todo(app, day)
        return todos(app, "get", {})
    item = next((t for t in [*data["items"], *examples] if t["id"] == body.get("id") and not t.get("deleted")), None)
    if method == "add":
        item = {"id": "U" + uuid4().hex, "source": "user_added", "completed": False,
                "priority": "medium", "time_slot": None, "added_at": clock.stamp()}
        require(str(body.get("details", "")).strip(), "Enter task details.")
        data["items"].append(item)
    require(item is not None, "That task is no longer available.")
    if method == "delete":
        item.update(deleted=True, deleted_at=clock.stamp())
    else:
        if method == "edit":
            item.setdefault("original_version", {k: item.get(k) for k in ("details", "priority", "time_slot")})
        if "details" in body:
            require(isinstance(body["details"], str) and body["details"].strip(), "Enter task details.")
            item["details"] = body["details"].strip()
        if "priority" in body:
            require(body["priority"] in ("low", "medium", "high"), "Select a priority.")
            item["priority"] = body["priority"]
        if "time_slot" in body:
            time_range(body["time_slot"])
            if body["time_slot"] != item.get("time_slot"):
                require(not any(other["id"] != item["id"] and not other.get("deleted")
                                and times_overlap(body["time_slot"], other.get("time_slot"))
                                for other in [*data["items"], *examples]),
                        "This time overlaps with an existing task. Choose a different time.")
            item["time_slot"] = body["time_slot"]
        if isinstance(body.get("completed"), bool):
            item["completed"] = body["completed"]
        if method == "edit":
            item.update(edited_by_user=True, edited_at=clock.stamp())
    if item.get("sample"):
        data.setdefault("sample_overrides", {})[item["id"]] = item
    store.write_json(rel, data)
    return item


def time_range(value):
    if not value:
        return None
    require(isinstance(value, str), "Enter a valid task time.")
    times = [to_min(part) for part in value.split("-")]
    require(len(times) == 1 or (len(times) == 2 and times[0] != times[1]),
            "Start and end must be different.")
    start = times[0]
    end = times[1] if len(times) == 2 else start + 1
    return start, end if end > start else end + 1440


def times_overlap(first, second):
    a, b = time_range(first), time_range(second)
    return bool(a and b and any(a[0] < b[1] + offset and b[0] + offset < a[1]
                                for offset in (-1440, 0, 1440)))


def make_todo(app, day):
    entries = (retrieval.get_this_week_plan(day) or {}).get("days", {}).get(str(day))
    require(entries is not None, "Generate a weekly plan covering this day first.")
    path = f"todos/{day}.json"
    previous = store.read_json(path) or {}
    kept = [task for task in previous.get("items", [])
            if task.get("deleted") or task.get("completed") or task.get("source") == "user_added"
            or task.get("edited_by_user")]
    occupied = [task for task in kept if not task.get("deleted")]
    new = []
    for entry in entries:
        uid = entry["slot_id"]
        time = f"{entry['start']}-{entry['end']}"
        if any(times_overlap(time, task.get("time_slot")) for task in occupied):
            continue
        kind = entry["kind"]
        new.append({"id": "T" + uuid4().hex, "details": entry["task"], "time_slot": time,
                    "priority": "medium" if kind == "work" else "low", "completed": False,
                    "source": {"misc": "misc_slot", "work": "generated"}.get(kind, "schedule_slot"),
                    "plan_slot_id": uid, "project_id": entry.get("project_id"), "module_id": entry.get("module_id")})
    kept_ids = {task["id"] for task in kept}
    original = [task for task in previous.get("original", []) if task["id"] in kept_ids]
    store.write_json(path, {**previous, "date": str(day), "generated_at": clock.stamp(),
                           "revision": previous.get("revision", 0) + 1, "plan_slots": entries,
                           "original": [*original, *new],
                           "items": sorted(kept + new, key=lambda task: task.get("time_slot") or "")})


def save_attachment(pid, upload):
    if not upload:
        return None
    filename = PureWindowsPath(str(upload["name"])).name
    require(Path(filename).suffix.lower() in (".pdf", ".docx"), "Upload a PDF or DOCX file.")
    content = base64.b64decode(upload["content"], validate=True)
    require(0 < len(content) <= 10 * 1024 * 1024, "Uploads must be at most 10 MB.")
    target = store.data_path(f"attachments/{pid}/{uuid4().hex}") / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return str(target)


def project_attachments(project, directory):
    """Map Classroom paths saved on an older checkout onto the current data folder."""
    root = (directory / "attachments" / project["id"]).resolve()
    if not root.is_relative_to((directory / "attachments").resolve()):
        return []
    found = {}
    for stored in project.get("attachments", []):
        original = Path(stored).resolve()
        local = (root / PureWindowsPath(stored).name).resolve()
        entry = original if original.is_relative_to(root) and original.exists() else local
        if not entry.is_relative_to(root):
            continue
        candidates = sorted(entry.rglob("*")) if entry.is_dir() else [entry]
        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved.is_file() and resolved.is_relative_to(root):
                found[resolved] = str(candidate.relative_to(entry.parent))
    return [{"name": name, "path": str(path)} for path, name in found.items()]


def remaining_ai_actions():
    return Limits(clock.now().date()).remaining_ai_actions()


@contextmanager
def user_ai_action():
    """Use one allowance after a requested action succeeds, on its start date."""
    limits = Limits(clock.now().date())
    require(limits.remaining_ai_actions() > 0,
            f"All {CFG.daily_ai_action_budget} AI actions have been used today. {RESET_NOTE}")
    yield
    limits.record_ai_action()


def deletion_available_on(project):
    return (date.fromisoformat(project["deadline"]) + timedelta(days=CFG.plan_delete_grace_days)
            if project.get("deadline") else None)


def queue_project_reference(project, plan):
    if not plan or not plan.get("modules"):
        return
    pid = project["id"]
    log = store.read_json("projects/time_log.json", {}).get(pid, {})
    record = {"project_id": pid, "title": project["title"], "description": project.get("text", ""),
              "deadline": project.get("deadline"), "completed": bool(project.get("completed")),
              "modules": plan["modules"], "planned_hours": plan.get("total_hours"),
              "actual_hours": log.get("hours"), "actual_days": len(log.get("dates", [])), "analyzed": False}
    store.write_json(f"projects/reference_queue/{pid}.json", record)


def review_project_references(app):
    for filename in store.list_files("projects/reference_queue"):
        rel = f"projects/reference_queue/{filename}"
        candidate = store.read_json(rel)
        if candidate["project_id"] in retrieval.get_projects():
            continue  # deletion did not commit
        references = retrieval.get_project_references()
        ids = {ref["project_id"] for ref in references}
        if candidate["project_id"] in ids:
            store.data_path(rel).unlink(missing_ok=True)
            continue
        if not gemini_reachable(app):
            return
        full = len(references) >= CFG.max_references

        def validate(reply):
            require(isinstance(reply, dict) and isinstance(reply.get("keep"), bool), "Return a boolean keep decision.")
            if reply["keep"]:
                replace = reply.get("replace_project_id")
                require(replace in ids if full and isinstance(replace, str) else not full and replace is None,
                        "At capacity, name one existing reference ID to replace. Otherwise use null.")
            return reply

        prompt = ("Decide whether this removed project is worth keeping as a planning reference compared with existing "
                  "references. Prefer informative examples of module choices, interests and work pace. If full and the "
                  "candidate is better, name the ID of one existing reference to replace. Otherwise discard the candidate. "
                  "Return JSON with keep (boolean), reason (string), replace_project_id (existing ID or null).\nCONTEXT_JSON: "
                  + json.dumps({"candidate": candidate, "references": references, "capacity": CFG.max_references}))
        try:
            decision = app.llm.generate_json(prompt, validator=validate, task="reference_decision")
        except (LimitReached, AllFallbacksExhausted):
            return
        if decision["keep"]:
            references = [ref for ref in references if ref["project_id"] != decision.get("replace_project_id")]
            store.write_json("projects/references.json", [*references, {**candidate, "saved_at": clock.stamp(),
                             "reason": str(decision.get("reason", ""))}])
        store.data_path(rel).unlink(missing_ok=True)


def refresh_after_project_plan(app, project_id):
    day = effective_day()
    if not retrieval.get_this_week_plan(day):
        return "Modules saved with estimated hours. Generate a weekly plan to schedule them."
    try:
        mapped = project_timing.map_modules(app, day, project_id)
    except (AllFallbacksExhausted, LimitReached) as error:
        return "Modules saved. Mapping to weekly slots is pending: " + str(error)
    if not mapped:
        return "Modules saved. There are no available weekly slots for this project. Add a slot through a weekly plan revision to schedule them."
    return "Modules and weekly plan updated."


def projects(app, method, body):
    rel = "projects/projects.json"
    records = retrieval.get_projects()
    pid = body.get("id")
    is_sample = body.get("sample") is True and method in ("get", "attachment", "modules")
    if method == "list":
        fields = ("id", "title", "deadline", "source", "status", "archived", "completed")
        if records:
            return sorted([{**{k: p.get(k) for k in fields},
                            "review_deletion": bool((eligible := deletion_available_on(p)) and clock.today() >= eligible)}
                           for p in records.values()],
                          key=lambda p: (bool(p["archived"]), p["deadline"] or "9999"))
        samples = [p for p in sample(rel).values() if p.get("source") == "gcr"]
        samples.sort(key=lambda p: (p["status"] == "planned", p.get("deadline") or ""), reverse=True)
        return [{**{k: p.get(k) for k in fields}, "sample": True, "archived": False} for p in samples]
    if is_sample:
        records = sample(rel)
    if method == "sync":
        from integrations.classroom import fetch_new
        require(CFG.credentials_file.is_file() or CFG.token_file.is_file(),
                "Add the Google Desktop OAuth client file as credentials.json in the Pause data folder before syncing.")
        CFG.data_dir.mkdir(parents=True, exist_ok=True)
        seen = set(app._state().get("seen_gcr_ids", []))
        for item in fetch_new(seen):
            app.ingest_project(item["title"], item["text"], item["deadline"], item["attachments"],
                               source="gcr", gcr_id=item["gcr_id"])
            seen.add(item["gcr_id"])
            app._set_state(seen_gcr_ids=sorted(seen))
        return projects(app, "list", {})
    if method == "add":
        pid = "p-" + uuid4().hex
        records[pid] = {"id": pid, "source": "user", "status": "unplanned", "plan_mode": "ai",
                        "added_on": str(clock.today()), "attachments": []}
    project = records.get(pid)
    require(project is not None and (not is_sample or project.get("source") == "gcr"), "Project not found.")
    plan_file = f"projects/plans/{pid}.json"
    if method in ("get", "attachment"):
        directory = ROOT / "data" if is_sample else CFG.data_dir
        files = project_attachments(project, directory)
        if method == "attachment":
            index = int(body["index"])
            require(0 <= index < len(files), "Attachment not found.")
            return files[index]
        plan_path = directory / plan_file
        plan = json.loads(plan_path.read_text(encoding="utf-8-sig")) if plan_path.is_file() else None
        if is_sample:
            plan = store.read_json(f"projects/sample_modules/{pid}.json", plan)
        eligible_on = deletion_available_on(project)
        return {"project": {**{k: v for k, v in project.items() if k != "attachments"}, "sample": is_sample,
                            "deletion_available_on": str(eligible_on) if eligible_on else None,
                            "can_delete": not is_sample and (not eligible_on or clock.today() >= eligible_on)},
                "plan": plan, "module_slots": project_timing.module_slots(pid, effective_day()) if not is_sample else {},
                "attachments": [{"index": i, "name": f["name"]} for i, f in enumerate(files)]}
    if method in ("add", "edit"):
        title = str(body.get("title", "")).strip()
        require(title, "Enter the project name.")
        deadline = date.fromisoformat(body["deadline"]).isoformat() if body.get("deadline") else None
        upload = save_attachment(pid, body.get("upload"))
        if upload:
            project.setdefault("attachments", []).append(upload)
        project.update(title=title, deadline=deadline, text=str(body.get("text", "")),
                       completed=bool(body.get("completed")))
        project["status"] = ("completed" if project["completed"] else
                             "planned" if (store.read_json(plan_file) or {}).get("modules") else "unplanned")
    elif method == "generate":
        require(not project.get("archived") and project["status"] == "unplanned", "This project is already planned or inactive.")
        with user_ai_action():
            result(app._plan_ai(pid))
        notice = refresh_after_project_plan(app, pid)
        return {**projects(app, "get", body), "notice": notice}
    elif method == "modules":
        modules = validate_modules(body["modules"]) if body["modules"] else []
        plan = {"project_id": pid, "modules": modules, "created_by": "user",
                "total_hours": round(sum(m["hours"] for m in modules), 2)}
        if is_sample:
            store.write_json(f"projects/sample_modules/{pid}.json", plan)
            return projects(app, "get", {"id": pid, "sample": True})
        previous_plan = retrieval.get_project_plan(pid) or {}
        if previous_plan.get("created_by") == "ai" or previous_plan.get("ai_mapping_enabled"):
            plan["ai_mapping_enabled"] = True
        store.write_json(plan_file, plan)
        if not project.get("completed"):
            project["status"] = "planned" if modules else "unplanned"
    elif method == "archive":
        project["archived"] = not project.get("archived", False)
    elif method == "delete":
        require(body.get("consent") is True, "Confirm permanent deletion.")
        eligible_on = deletion_available_on(project)
        require(not eligible_on or clock.today() >= eligible_on,
                f"This project is retained until {eligible_on}, two weeks past the deadline.")
        queue_project_reference(project, retrieval.get_project_plan(pid))
        records.pop(pid)
        store.write_json(rel, records)
        store.data_path(plan_file).unlink(missing_ok=True)
        shutil.rmtree(store.data_path(f"attachments/{pid}"), ignore_errors=True)
        review_project_references(app)
        return {"ok": True}
    store.write_json(rel, records)
    return projects(app, "get", {"id": pid})


def archive_todos(app, day):
    pending = []
    for filename in store.list_files("todos"):
        closed = date.fromisoformat(Path(filename).stem)
        if closed >= day:
            continue
        arc_rel = f"todos/archive/{closed}.json"
        archive = store.read_json(arc_rel)
        if archive and archive.get("processed"):
            continue
        todo = store.read_json(f"todos/{filename}")
        if not todo.get("generated_at") and not todo["items"]:
            continue
        final = [t for t in todo["items"] if not t.get("deleted")]
        diff = app._diff(todo.get("original", []), final)
        leftovers = [t for t in final if not t.get("completed") and t.get("source") != "schedule_slot"]
        archive = {"date": str(closed), "original": todo.get("original", []),
                   "final": todo["items"], "diff": diff, "leftovers": leftovers,
                   "learned": bool((archive or {}).get("learned")), "processed": False}
        if archive != store.read_json(arc_rel):
            store.write_json(arc_rel, archive)
        if not archive["processed"]:
            pending.append((arc_rel, archive))
    return pending


def update_progress():
    """Rebuild progress from immutable closed days so retries cannot double count hours."""
    progress, log = {}, {}
    for name in store.list_files("todos/archive"):
        archive = store.read_json(f"todos/archive/{name}")
        for task in archive["final"]:
            project = task.get("project_id")
            module = task.get("module_id")
            if not (project and module and task.get("completed") and not task.get("deleted")):
                continue
            hours = _hours(task.get("time_slot") or "")
            modules = progress.setdefault(project, {})
            modules[module] = modules.get(module, 0) + hours
            record = log.setdefault(project, {"hours": 0, "dates": []})
            record["hours"] += hours
            if archive["date"] not in record["dates"]:
                record["dates"].append(archive["date"])
    for rel, data in (("projects/progress.json", progress), ("projects/time_log.json", log)):
        if store.read_json(rel, {}) != data:
            store.write_json(rel, data)
    return log


def unfinished(archives):
    seen = set()
    leftovers = []
    for archive in reversed(archives):
        for task in archive["final"]:
            if task.get("source") == "schedule_slot":
                continue
            key = (task.get("project_id"), task.get("module_id"), task["details"].strip().casefold())
            if key not in seen and not (task.get("deleted") or task.get("completed")):
                leftovers.append(task)
            seen.add(key)
    return leftovers


def roll_week(app, day, last_week):
    monday = clock.week_start(day)
    previous_plan = retrieval.get_week_plan(last_week)
    archives = [a for i in range(7)
                if (a := store.read_json(f"todos/archive/{last_week + timedelta(days=i)}.json"))]
    if app._state().get("web_learning") != str(monday):
        references = retrieval.get_project_references()
        new_references = [ref for ref in references if not ref.get("analyzed")]
        schedule = retrieval.get_current_schedule() or {}
        # Only the baseline entering the week and changes up through Sunday inform this synthesis.
        history = schedule.get("history", [])
        dated_history = [(effective_day(datetime.fromisoformat(timestamp)), v) for v in history
                         if (timestamp := v.get("saved_at") or v.get("created_at"))]
        end = last_week + timedelta(days=7)
        prior = [v for d, v in dated_history if d < last_week]
        during = [v for d, v in dated_history if last_week <= d < end]
        schedule = [*prior[-1:], *during] if history else [schedule]
        outcome = app._run("synthesis", SYNTHESIS, {
            "summary": {"schedule": schedule, "plan": previous_plan.get("history") or [previous_plan],
                        "todos": [{k: v for k, v in archive.items() if k not in ("leftovers", "processed")}
                                  for archive in archives]},
            "new_project_references": new_references,
        })
        if not outcome.ok:
            return False
        if new_references:
            store.write_json("projects/references.json", [
                ref if ref.get("analyzed") else {**ref, "analyzed": True, "analyzed_on": str(day)}
                for ref in references])
        app._set_state(web_learning=str(monday))
    leftovers = [*unfinished(archives), *previous_plan.get("unscheduled", [])]
    represented = {t.get("plan_slot_id") for arc in archives for t in arc["final"]}
    leftovers.extend({"details": e["details"] or e["task"], "project_id": e["project_id"],
                      "module_id": e["module_id"]}
                     for entries in previous_plan["days"].values() for e in entries
                     if e["kind"] == "work" and not e["generic"] and e["slot_id"] not in represented)
    outcome = make_plan(app, "web_rollover", day, leftovers)
    if outcome.ok:
        app._set_state(web_rollover=str(monday))
    return outcome.ok


def gemini_reachable(app):
    """Check connectivity only when an AI maintenance action is due."""
    if isinstance(app.llm, MockLLM):
        return True
    if not CFG.api_key:
        return False
    try:
        with urlopen(Request("https://generativelanguage.googleapis.com/", method="HEAD"), timeout=3):
            return True
    except HTTPError as error:
        # The endpoint responded, even though the probe sent no API key or data.
        error.close()
        return True
    except OSError:
        return False


def maintenance(app):
    """At the refresh cutoff, close the workday and roll the week after Sunday."""
    now = clock.now()
    day = effective_day(now)
    pending = archive_todos(app, day)
    if now < review_due_at(day, now):
        return {"ok": True, "deferred": True}
    update_progress()
    monday = clock.week_start(day)
    previous_weeks = [date.fromisoformat(Path(name).stem) for name in store.list_files("weekly_plans")
                      if Path(name).stem < str(monday)]
    latest = retrieval.get_week_plan(max(previous_weeks)) if previous_weeks else None
    already_used_ai = any(entry.get("source") in ("web_generate", "web_revision", "web_rollover")
                          for entry in (latest or {}).get("history", []))
    state = app._state()
    rollover_due = bool(previous_weeks and (state.get("web_weekly_enabled") or state.get("web_todo_enabled") or already_used_ai)
                        and state.get("web_rollover") != str(monday))
    ai_enabled = bool(state.get("web_weekly_enabled") or state.get("web_todo_enabled"))
    replan_due = bool(pending and ai_enabled)
    if (rollover_due or replan_due) and not gemini_reachable(app):
        return {"ok": True, "deferred": True}
    if rollover_due:
        if not roll_week(app, day, max(previous_weeks)):
            return {"ok": False}
    if rollover_due:
        last_week = max(previous_weeks)
        reviewed = [(rel, arc) for rel, arc in pending
                    if last_week <= date.fromisoformat(arc["date"]) < last_week + timedelta(days=7)]
        for rel, archive in reviewed:
            store.write_json(rel, {**archive, "processed": True})
        pending = [(rel, arc) for rel, arc in pending if (rel, arc) not in reviewed]
    if pending and ai_enabled:
        unlearned = [(rel, arc) for rel, arc in pending if not arc.get("learned")]
        if unlearned:
            outcome = app._run("synthesis", SYNTHESIS, {
                "summary": {"period": "daily", "todos": [arc for _, arc in unlearned]},
            })
            if not outcome.ok:
                return {"ok": False}
            for rel, archive in unlearned:
                archive["learned"] = True
                store.write_json(rel, archive)
        archives = [archive for _, archive in pending]
        current_plan = retrieval.get_this_week_plan(day) or {}
        leftovers = [*unfinished(archives), *current_plan.get("unscheduled", [])]
        outcome = make_plan(app, "end_of_day_diff", day, leftovers, todo_review=archives)
        if not outcome.ok:
            return {"ok": False}
        for rel, archive in pending:
            store.write_json(rel, {**archive, "processed": True})
    review_project_references(app)
    return {"ok": True}


def main():
    body = json.load(sys.stdin)
    group, method = sys.argv[1:3]
    app = App(MockLLM() if "--mock" in sys.argv else None)
    if group == "profile":
        return profile(app, body) if method == "save" else retrieval.get_user_traits()["self_reported"]
    if group == "maintenance":
        return maintenance(app)
    if group == "budget":
        return {"remaining": remaining_ai_actions(), "total": CFG.daily_ai_action_budget}
    return {"schedule": schedule, "weekly": weekly, "todos": todos, "projects": projects}[group](app, method, body)


if __name__ == "__main__":
    try:
        print(json.dumps({"data": main()}))
    except (ValidationError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}))
