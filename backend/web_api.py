"""Authenticated web operations. Express supplies the account-specific data directory."""
import base64
import json
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path, PureWindowsPath
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

import retrieval
from agents.scheduler_agent import CREATE_SCHEDULE, CREATE_WEEKLY_PLAN, SYNTHESIS
from config import CFG, ROOT
from core import clock, schedule_io, store
from core.errors import ValidationError
from core.llm_client import MockLLM
from core.validation import to_min, validate_modules
from orchestrator import App, _hours

CFG.max_schedules_per_day = 2
CFG.max_project_plans_per_day = CFG.max_project_plans_first_day = 1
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


def profile(app, body):
    slots = body.get("slots", [])
    require(isinstance(slots, list) and all(isinstance(s, dict) and s.get("type") in ("course", "job") for s in slots),
            "Enter a list of course or work slots.")
    normalized = schedule_io.validate_slots([
        {"day": s.get("day"), "start": s.get("start"), "end": s.get("end"),
         "activity": s.get("name"), "kind": "fixed"} for s in slots
    ]) if slots else []
    refresh = body.get("refreshTime", "00:00")
    to_min(refresh)
    job_times = {(s["day"], s["start"]) for s in slots if s["type"] == "job"}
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
                "canRevise": bool(old) and old.get("revised_on") != str(clock.today())}
    if method == "edit":
        baseline = old or template_schedule()
        rows = body["slots"]
        slots = schedule_io.validate_slots(rows) if rows else []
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
    require(not revise or old.get("revised_on") != str(clock.today()), "You can reschedule once per day.")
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
                "canRevise": bool(old) and not old.get("user_revision")}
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
            if entry != previous:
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
        require(not revise or not old.get("user_revision"), "This week's AI revision has already been used.")
        reason = "web_revision" if revise else "web_generate"
        result(make_plan(app, reason, day, (old or {}).get("unscheduled"), feedback=str(body.get("feedback", ""))))
        app._set_state(web_weekly_enabled=True)
    return weekly(app, "get", {})


def make_plan(app, reason, day, leftovers=None, feedback="", todo_review=None):
    carryover = []
    seen = set()
    for task in leftovers or []:
        key = (task.get("project_id"), task.get("module_id"), task["details"].strip().casefold())
        if key not in seen:
            carryover.append({**task, "carryover_id": f"carry-{len(carryover) + 1}"})
            seen.add(key)
    return app._run("weekly_plan", CREATE_WEEKLY_PLAN, {
        "plan_from": str(day), "reason": reason, "leftovers": carryover,
        "feedback": feedback, "web_history": True, "todo_review": todo_review,
    }, reason)


def todos(app, method, body):
    day = effective_day()
    rel = f"todos/{day}.json"
    data = store.read_json(rel)
    if method == "get":
        data = data or {}
        showing_sample = not data.get("generated_at")
        examples = ([{**t, "sample": True} for t in sample("todos/2026-11-11.json")["items"]]
                    if showing_sample else [])
        return {**data, "date": str(day), "sample": showing_sample,
                "items": [t for t in [*examples, *data.get("items", [])] if not t.get("deleted")]}
    if method == "generate":
        if not data or not data.get("generated_at"):
            make_todo(app, day)
        app._set_state(web_todo_enabled=True)
        return todos(app, "get", {})
    data = data or {"date": str(day), "original": [], "items": []}
    item = next((t for t in data["items"] if t["id"] == body.get("id") and not t.get("deleted")), None)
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
            if body["time_slot"]:
                times = [to_min(part) for part in body["time_slot"].split("-")]
                require(len(times) == 1 or (len(times) == 2 and times[0] != times[1]), "Start and end must be different.")
            item["time_slot"] = body["time_slot"]
        if isinstance(body.get("completed"), bool):
            item["completed"] = body["completed"]
        if method == "edit":
            item.update(edited_by_user=True, edited_at=clock.stamp())
    store.write_json(rel, data)
    return item


def make_todo(app, day):
    previous = CFG.fake_today
    CFG.fake_today = day
    try:
        plan = retrieval.get_this_week_plan()
        require(plan and str(day) in plan["days"], "Generate a weekly plan covering this day first.")
        from agents.scheduler_agent import CREATE_TODO
        result(app._run("todo", CREATE_TODO, {"reason": "daily", "web_history": True}))
    finally:
        CFG.fake_today = previous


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


def projects(app, method, body):
    rel = "projects/projects.json"
    records = retrieval.get_projects()
    pid = body.get("id")
    is_sample = body.get("sample") is True and method in ("get", "attachment", "modules")
    if method == "list":
        fields = ("id", "title", "deadline", "source", "status", "archived", "completed")
        if records:
            return sorted([{k: p.get(k) for k in fields} for p in records.values()],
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
        return {"project": {**{k: v for k, v in project.items() if k != "attachments"}, "sample": is_sample},
                "plan": plan, "attachments": [{"index": i, "name": f["name"]} for i, f in enumerate(files)]}
    if method in ("add", "edit"):
        title = str(body.get("title", "")).strip()
        require(title, "Enter the project name.")
        deadline = date.fromisoformat(body["deadline"]).isoformat() if body.get("deadline") else None
        require(deadline or method == "edit", "Select a deadline.")
        upload = save_attachment(pid, body.get("upload"))
        if upload:
            project.setdefault("attachments", []).append(upload)
        project.update(title=title, deadline=deadline, text=str(body.get("text", "")),
                       completed=bool(body.get("completed")))
        project["status"] = ("completed" if project["completed"] else
                             "planned" if store.exists(plan_file) else "unplanned")
    elif method == "generate":
        require(not project.get("archived") and project["status"] == "unplanned", "This project is already planned or inactive.")
        result(app._plan_ai(pid))
        return projects(app, "get", body)
    elif method == "modules":
        modules = validate_modules(body["modules"]) if body["modules"] else []
        plan = {"project_id": pid, "modules": modules, "created_by": "user",
                "total_hours": round(sum(m["hours"] for m in modules), 2)}
        if is_sample:
            store.write_json(f"projects/sample_modules/{pid}.json", plan)
            return projects(app, "get", {"id": pid, "sample": True})
        store.write_json(plan_file, plan)
        if not project.get("completed"):
            project["status"] = "planned" if modules else "unplanned"
    elif method == "archive":
        project["archived"] = not project.get("archived", False)
    elif method == "delete":
        require(body.get("consent") is True, "Confirm permanent deletion.")
        require(project.get("archived"), "Archive this project first.")
        cutoff = clock.today() - timedelta(days=CFG.plan_delete_grace_days)
        require(project.get("completed") or not project["deadline"] or date.fromisoformat(project["deadline"]) <= cutoff,
                "Unfinished projects with a deadline are kept until two weeks after it.")
        records.pop(pid)
        store.write_json(rel, records)
        store.data_path(plan_file).unlink(missing_ok=True)
        shutil.rmtree(store.data_path(f"attachments/{pid}"), ignore_errors=True)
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
        final = [t for t in todo["items"] if not t.get("deleted")]
        diff = app._diff(todo.get("original", []), final)
        leftovers = [t for t in final if not t.get("completed")]
        needs_review = bool(leftovers or any(diff[k] for k in
                            ("added_by_user", "deleted_by_user", "modified_by_user")))
        archive = {"date": str(closed), "original": todo.get("original", []),
                   "final": todo["items"], "diff": diff, "leftovers": leftovers,
                   "processed": not needs_review or week_file(closed) != week_file(day)}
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
            key = (task.get("project_id"), task.get("module_id"), task["details"].strip().casefold())
            if key not in seen and not (task.get("deleted") or task.get("completed")):
                leftovers.append(task)
            seen.add(key)
    return leftovers


def roll_week(app, day, last_week, project_time):
    monday = clock.week_start(day)
    previous_plan = retrieval.get_week_plan(last_week)
    archives = [a for i in range(7)
                if (a := store.read_json(f"todos/archive/{last_week + timedelta(days=i)}.json"))]
    if app._state().get("web_learning") != str(monday):
        references = {r["project_id"] for r in retrieval.get_project_references()}
        candidates = [{"project_id": p["id"], "title": p["title"], "actual_hours": project_time[p["id"]]["hours"],
                       "planned_hours": (retrieval.get_project_plan(p["id"]) or {}).get("total_hours")}
                      for p in retrieval.get_projects().values()
                      if p.get("completed") and p["id"] in project_time and p["id"] not in references]
        candidates = [c for c in candidates if c["actual_hours"] and c["planned_hours"]]
        schedule = retrieval.get_current_schedule()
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
            "reference_candidates": candidates,
        })
        if not outcome.ok:
            return False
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
    day = effective_day()
    pending = archive_todos(app, day)
    project_time = update_progress()
    monday = clock.week_start(day)
    previous_weeks = [date.fromisoformat(Path(name).stem) for name in store.list_files("weekly_plans")
                      if Path(name).stem < str(monday)]
    latest = retrieval.get_week_plan(max(previous_weeks)) if previous_weeks else None
    already_used_ai = any(entry.get("source") in ("web_generate", "web_revision", "web_rollover")
                          for entry in (latest or {}).get("history", []))
    state = app._state()
    rollover_due = bool(previous_weeks and (state.get("web_weekly_enabled") or state.get("web_todo_enabled") or already_used_ai)
                        and state.get("web_rollover") != str(monday))
    current_plan = retrieval.get_this_week_plan(day)
    replan_due = bool(pending and current_plan and (state.get("web_weekly_enabled") or state.get("web_todo_enabled")))
    todo = store.read_json(f"todos/{day}.json")
    todo_due = bool(state.get("web_todo_enabled") and not (todo and todo.get("generated_at"))
                    and current_plan and str(day) in current_plan["days"])
    if (rollover_due or replan_due or todo_due) and not gemini_reachable(app):
        return {"ok": True, "deferred": True}
    if rollover_due:
        if not roll_week(app, day, max(previous_weeks), project_time):
            return {"ok": False}
    if replan_due:
        archives = [data for _, data in pending]
        current_plan = retrieval.get_this_week_plan(day)
        leftovers = [*unfinished(archives), *current_plan.get("unscheduled", [])]
        outcome = make_plan(app, "end_of_day_diff", day, leftovers, todo_review=archives)
        if not outcome.ok:
            return {"ok": False}
        for rel, archive in pending:
            store.write_json(rel, {**archive, "processed": True})
    if app._state().get("web_todo_enabled"):
        todo = store.read_json(f"todos/{day}.json")
        plan = retrieval.get_this_week_plan(day)
        if not (todo and todo.get("generated_at")) and plan and str(day) in plan["days"]:
            make_todo(app, day)
    return {"ok": True}


def main():
    body = json.load(sys.stdin)
    group, method = sys.argv[1:3]
    app = App(MockLLM() if "--mock" in sys.argv else None)
    if group == "profile":
        return profile(app, body) if method == "save" else retrieval.get_user_traits()["self_reported"]
    if group == "maintenance":
        return maintenance(app)
    return {"schedule": schedule, "weekly": weekly, "todos": todos, "projects": projects}[group](app, method, body)


if __name__ == "__main__":
    try:
        print(json.dumps({"data": main()}))
    except (ValidationError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}))
