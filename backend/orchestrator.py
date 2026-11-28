"""
orchestrator.py - the "Triggers" section of the plan, as code.

App owns the two agents' actions and wires the triggers together:

  first run / sign up        -> schedule (user template, or AI) -> project plans -> weekly plan -> today's todo
  new project (Classroom/UI) -> stored; planned next day (same day if deadline is today / urgent)
  schedule edited / reschedule -> weekly plan remade (then paused for the day if edited by hand after a plan exists)
  weekly plan edited / replan  -> today's todo updated
  todo edited                  -> stored; at end of day original vs modified archived, leftovers rescheduled
  end of week                  -> original vs user-modified compared and synthesised into user traits

Every public method returns a short human-readable string (or a list of them), so the CLI
and a future frontend can show it directly.
"""
from __future__ import annotations

import shutil
from datetime import date, timedelta
from pathlib import Path

import retrieval
from agents.planner_agent import PLAN_PROJECT
from agents.scheduler_agent import CREATE_SCHEDULE, CREATE_TODO, CREATE_WEEKLY_PLAN, SYNTHESIS
from config import CFG
from core import clock, schedule_io, store
from core.controller import ActionController, ActionResult
from core.errors import LimitReached, ValidationError
from core.limits import Limits
from core.llm_client import LLMClient
from core.memory import EpisodicMemory
from core.validation import slot_minutes, to_min, validate_modules, validate_todo_items


def _hours(time_slot: str) -> float:
    """'18:00-19:30' -> 1.5. A malformed time slot (hand-edited JSON) counts as 0 instead of crashing."""
    try:
        a, b = time_slot.split("-")
        return slot_minutes(a, b) / 60
    except (ValueError, ValidationError):
        return 0.0


class App:
    def __init__(self, llm=None):
        self.llm = llm or LLMClient()
        self.episodic = EpisodicMemory()
        self.services: dict = {}
        self.controller = ActionController(self.llm, self.services)
        self.services["plan_project"] = lambda pid: self._plan_ai(pid)   # lets the scheduler call the planner

    # ================================================================== small helpers
    @staticmethod
    def _state() -> dict:
        return store.read_json("state.json", {}) or {}

    def _set_state(self, **kw) -> None:
        s = self._state()
        s.update(kw)
        store.write_json("state.json", s)

    def _run(self, kind: str, spec, params: dict, reason: str = "") -> ActionResult:
        """Check the day's limit, run the action, consume the limit only if it completed."""
        lim = Limits()
        try:
            lim.check(kind, reason)
        except LimitReached as e:
            return ActionResult(False, "blocked", str(e))
        result = self.controller.run(spec, params)
        lim = Limits()  # re-read: the LLM client wrote llm_calls meanwhile
        lim.consume(kind, reason) if result.ok else lim.record_failure(kind)
        return result

    def _first_run_mark(self) -> None:
        if not self._state().get("first_run_date"):
            self._set_state(first_run_date=str(clock.today()))

    # ================================================================== settings (sign up / later changes)
    SETTING_FIELDS = {"hobbies": "list", "routines": "text", "courses": "json", "constraints": "text", "preferences": "text"}

    def signup(self, self_reported: dict) -> str:
        """
        Save the user's settings: hobbies, routines (free text, can be long), courses [{name, day, start, end}],
        constraints, preferences. Only the fields you pass are replaced - the others are kept.
        """
        traits = store.read_json("traits.json", {}) or {}
        traits.setdefault("self_reported", {}).update(self_reported)
        traits.setdefault("learned", {})
        traits.setdefault("updates", [])
        store.write_json("traits.json", traits)
        self._first_run_mark()
        return "Profile saved."

    def settings_set(self, field: str, value: str) -> str:
        """Change ONE setting later (new timetable, new hobby, semester changed...). Follow with reschedule() to apply it."""
        import json
        if field not in self.SETTING_FIELDS:
            return f"Unknown setting '{field}'. Choose from: {', '.join(self.SETTING_FIELDS)}."
        kind = self.SETTING_FIELDS[field]
        if kind == "list":
            parsed = [x.strip() for x in value.split(",") if x.strip()]
        elif kind == "json":                       # courses: JSON list of {name, day, start, end}
            parsed = json.loads(value)
            for c in parsed:
                if c.get("day") not in schedule_io.DAYS or not c.get("name"):
                    raise ValidationError(f"every course needs a name and a day in {schedule_io.DAYS}: {c}")
                if not slot_minutes(c["start"], c["end"]):
                    raise ValidationError(f"course '{c['name']}' must have different start and end times")
        else:
            parsed = value
        self.signup({field: parsed})
        self.episodic.log_user_event("settings_changed", {"field": field})
        return f"'{field}' updated. Run reschedule to rebuild your schedule with it."

    def add_update(self, text: str, valid_until: str | None = None) -> str:
        """
        A dated note for the AI, e.g. "extra class Wed 15:00-17:00 this week" or "semester has changed, new
        timetable is ...". Notes with valid_until stop applying after that date. Passed to the LLM verbatim.
        """
        if valid_until:
            date.fromisoformat(valid_until)
        traits = store.read_json("traits.json", {"self_reported": {}, "learned": {}, "updates": []})
        traits.setdefault("updates", [])
        uid = f"U{max([int(u['id'][1:]) for u in traits['updates']] + [0]) + 1}"
        traits["updates"].append({"id": uid, "text": text, "added_on": str(clock.today()), "valid_until": valid_until})
        store.write_json("traits.json", traits)
        self.episodic.log_user_event("settings_update_added", {"id": uid, "text": text})
        return f"Update {uid} saved. Run reschedule to apply it."

    def remove_update(self, update_id: str) -> str:
        traits = store.read_json("traits.json", {}) or {}
        before = len(traits.get("updates", []))
        traits["updates"] = [u for u in traits.get("updates", []) if u["id"] != update_id]
        if len(traits["updates"]) == before:
            return f"No update {update_id}."
        store.write_json("traits.json", traits)
        return f"Update {update_id} removed."

    # ================================================================== schedule
    def import_template(self, path: str, rating: int | None = None) -> str:
        """User brings their own schedule (json {'slots': [...]} or the xlsx format we produce). Costs no AI generation."""
        import json
        p = Path(path)
        slots = schedule_io.read_workbook(p) if p.suffix == ".xlsx" else schedule_io.validate_slots(json.loads(p.read_text())["slots"] if p.suffix == ".json" else [])
        self._first_run_mark()
        self._write_schedule(slots, "user_template")
        store.write_json(f"schedule/templates/user-{clock.now():%Y%m%d%H%M%S}.json",
                         {"source": "user", "rating": rating, "saved_at": clock.stamp(), "slots": slots})
        return "Your schedule was imported. " + self._after_schedule_change(manual=True)

    def _write_schedule(self, slots: list, source: str) -> None:
        old = retrieval.get_current_schedule()
        if old:
            store.write_json(f"schedule/history/{clock.now():%Y%m%d-%H%M%S}.json", old)
        store.write_json("schedule/current.json", {"version": 1, "source": source, "created_at": clock.stamp(), "slots": slots})
        schedule_io.write_workbook(slots, store.data_path("schedule/current.xlsx"))

    def ensure_schedule(self) -> str:
        """First run trigger: if no schedule exists (and the user gave no template), AI makes the first one."""
        if retrieval.get_current_schedule():
            return "Schedule already exists."
        self._first_run_mark()
        return self._run("schedule", CREATE_SCHEDULE, {"source": "ai"}).message

    def reschedule(self, feedback: str = "") -> str:
        """User asks for another AI schedule (try again). Weekly plan is then remade automatically."""
        res = self._run("schedule", CREATE_SCHEDULE, {"source": "ai", "reschedule": True, "feedback": feedback})
        if not res.ok:
            return res.message
        return res.message + "\n" + self.make_weekly_plan("reschedule")

    def rate_schedule(self, rating: int) -> str:
        """Rating >= 4 makes the current schedule a reusable template (shown to the AI next time)."""
        cur = retrieval.get_current_schedule()
        if not cur:
            return "No schedule to rate."
        store.write_json(f"schedule/templates/rated-{clock.now():%Y%m%d%H%M%S}.json",
                         {"source": "ai", "rating": rating, "saved_at": clock.stamp(), "slots": cur["slots"]})
        return "Thanks, rating saved."

    def sync_schedule_edits(self) -> str:
        """Detect manual edits made in the Excel workbook and treat them as a manual schedule modification."""
        xlsx = store.data_path("schedule/current.xlsx")
        cur = retrieval.get_current_schedule()
        if not (xlsx.exists() and cur):
            return "No schedule workbook yet."
        try:
            slots = schedule_io.read_workbook(xlsx)
        except ValidationError as e:
            return f"The workbook has a problem, nothing changed: {e}"
        if slots == cur["slots"]:
            return "No changes found in the workbook."
        self._write_schedule(slots, "user_manual")
        self.episodic.log_user_event("schedule_manual_edit", {"slots_before": len(cur["slots"]), "slots_after": len(slots)})
        return "Schedule edits saved. " + self._after_schedule_change(manual=True)

    def _after_schedule_change(self, manual: bool) -> str:
        """
        Schedule changed by hand -> weekly plan is remade automatically. BUT the plan says that after
        manual changes weekly planning stays paused until next day, so: if a weekly plan was already
        made today we pause (and mark the plan stale for tomorrow) instead of spending the AI again.
        """
        lim = Limits()
        if manual and lim.weekly_plans_made_today() > 0:
            self._set_state(weekly_paused_on=str(clock.today()), weekly_plan_stale=True)
            return "Weekly planning is paused until tomorrow; the plan will be rebuilt from your new schedule then."
        return self.make_weekly_plan("auto")

    # ================================================================== projects
    def ingest_project(self, title: str, text: str = "", deadline: str | None = None, attachments: list | None = None,
                       source: str = "user", gcr_id: str | None = None, plan_mode: str = "ai") -> dict | None:
        """Store a new project (from Classroom or the user). Planned later by the daily cycle, or at once if urgent."""
        import hashlib
        projects = retrieval.get_projects()
        key = gcr_id or f"{title}|{deadline}"
        pid = "p-" + hashlib.sha1(key.encode()).hexdigest()[:8]
        if pid in projects:
            return None  # already known (Classroom polling returns old items too)
        if deadline:
            date.fromisoformat(deadline)  # raises on bad format
        stored = []
        for a in attachments or []:       # copy attachments next to the data so they survive the original location
            src, dst = Path(a), store.data_path(f"attachments/{pid}") / Path(a).name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dst, dirs_exist_ok=True) if src.is_dir() else shutil.copy(src, dst)
            stored.append(str(dst))
        projects[pid] = {"id": pid, "title": title, "text": text, "deadline": deadline, "source": source,
                         "gcr_id": gcr_id, "attachments": stored, "status": "unplanned", "plan_mode": plan_mode,
                         "added_on": str(clock.today())}
        store.write_json("projects/projects.json", projects)
        self.episodic.log_user_event("project_added", {"id": pid, "title": title, "source": source})
        return projects[pid]

    def _is_urgent(self, p: dict) -> bool:
        return bool(p["deadline"]) and (date.fromisoformat(p["deadline"]) - clock.today()).days <= CFG.urgent_days

    def handle_urgent(self, p: dict) -> str:
        """A new urgent project must not wait for tomorrow: plan it now and remake the weekly plan."""
        if not self._is_urgent(p) or not retrieval.get_current_schedule():
            return ""
        msgs = [self._plan_ai(p["id"]).message]
        if retrieval.get_project_plan(p["id"]):
            msgs.append(self.make_weekly_plan("urgent_project"))
        return "\n".join(msgs)

    def _plan_ai(self, pid: str) -> ActionResult:
        return self._run("project_plan", PLAN_PROJECT, {"project_id": pid, "mode": "ai"})

    def plan_project_manual(self, pid: str, modules: list) -> str:
        """User writes the modules themselves: no AI call, no daily plan quota used."""
        projects = retrieval.get_projects()
        if pid not in projects:
            return f"No project '{pid}'."
        mods = validate_modules(modules)
        store.write_json(f"projects/plans/{pid}.json", {"project_id": pid, "created_at": clock.stamp(), "created_by": "user",
                                                       "total_hours": round(sum(m["hours"] for m in mods), 2), "modules": mods})
        projects[pid].update(status="planned", planned_on=str(clock.today()))
        store.write_json("projects/projects.json", projects)
        self.episodic.log_user_event("project_plan_manual", {"project_id": pid})
        if Limits().weekly_plans_made_today() > 0:   # manual plan change after today's weekly plan: pause
            self._set_state(weekly_paused_on=str(clock.today()), weekly_plan_stale=True)
            return "Plan saved. Weekly planning is paused until tomorrow."
        return "Plan saved."

    def plan_pending_projects(self) -> list[str]:
        """
        Plan unplanned projects, soonest deadline first, within today's cap (2; 5 on the first day).
        Projects that arrived TODAY wait until tomorrow unless the deadline is today (or it is the first day).
        """
        today, first = str(clock.today()), self._state().get("first_run_date")
        msgs = []
        for p in retrieval.get_current_projects():
            if p["status"] != "unplanned" or p["plan_mode"] != "ai" or p.get("source") == "gcr":
                continue
            if p["added_on"] == today and today != first and p["deadline"] != today:
                continue
            res = self._plan_ai(p["id"])
            msgs.append(f"{p['title']}: {res.message}")
            if res.status == "blocked":
                break  # daily cap reached; remaining projects wait for tomorrow
        return msgs

    def deletable_plans(self) -> list[str]:
        """Plans whose deadline passed more than 2 weeks ago. They are only deleted with the user's consent."""
        cutoff = clock.today() - timedelta(days=CFG.plan_delete_grace_days)
        return [p["id"] for p in retrieval.get_projects().values()
                if p["deadline"] and date.fromisoformat(p["deadline"]) < cutoff and store.exists(f"projects/plans/{p['id']}.json")]

    def delete_project_plan(self, pid: str, consent: bool) -> str:
        if pid not in self.deletable_plans():
            return "That plan cannot be deleted yet (it must be 2+ weeks past its deadline)."
        if not consent:
            return "I only delete a plan with your consent."
        store.data_path(f"projects/plans/{pid}.json").unlink()
        projects = retrieval.get_projects()
        projects[pid]["status"] = "completed"
        store.write_json("projects/projects.json", projects)
        return "Plan deleted."

    # ================================================================== weekly plan / todo

    def _export_plan_view(self) -> None:
        """Regenerate data/exports/weekly_plan.xlsx (view only) from the weekly-plan JSON files."""
        plans = [p for p in (retrieval.get_week_plan(m) for m in schedule_io.horizon_weeks(clock.today())) if p]
        path = store.data_path("exports/weekly_plan.xlsx")
        path.parent.mkdir(parents=True, exist_ok=True)
        schedule_io.write_plan_workbook(plans, retrieval.get_projects(), path)

    def _weekly_plan_needed(self) -> bool:
        today = clock.today()
        if self._state().get("weekly_plan_stale") and not Limits().weekly_paused():
            return True
        if not all(store.exists(f"weekly_plans/{m}.json") for m in schedule_io.horizon_weeks(today)):
            return True
        plan = retrieval.get_this_week_plan(today)
        return str(today) not in plan["days"]

    def make_weekly_plan(self, reason: str = "auto", leftovers: list | None = None, plan_from: date | None = None) -> str:
        if not retrieval.get_current_schedule():
            return "There is no schedule yet, so I can't make a weekly plan."
        params = {"reason": reason, "leftovers": leftovers or []}
        if plan_from:
            params["plan_from"] = str(plan_from)
        res = self._run("weekly_plan", CREATE_WEEKLY_PLAN, params, reason)
        if not res.ok:
            return res.message
        self._set_state(weekly_plan_stale=False)
        self._export_plan_view()
        extra = "" if plan_from else "\n" + self.make_todo("plan_changed")  # new plan -> today's todo follows it
        return res.message + extra

    def make_todo(self, reason: str = "daily", leftovers: list | None = None) -> str:
        plan = retrieval.get_this_week_plan()
        if not plan or str(clock.today()) not in plan["days"]:
            return "There is no weekly plan for today yet, so no todo list."
        return self._run("todo", CREATE_TODO, {"reason": reason, "leftovers": leftovers or []}).message

    def replan(self) -> str:
        """User asks for a replan: today's todo is rebuilt from the current weekly plan (finished tasks are kept)."""
        return self.make_todo("replan")

    def edit_plan_slot(self, slot_id: str, task: str | None = None, details: str | None = None) -> str:
        """Manual weekly-plan edit -> todo updated automatically; weekly planning paused until tomorrow."""
        day = slot_id.split("@")[0]
        monday = clock.week_start(date.fromisoformat(day))
        plan = retrieval.get_week_plan(monday)
        entry = next((e for e in (plan or {}).get("days", {}).get(day, []) if e["slot_id"] == slot_id), None)
        if not entry:
            return f"No plan slot '{slot_id}'."
        entry.update(generic=False, modified_by_user=True)
        if task:
            entry["task"] = task
        if details is not None:
            entry["details"] = details
        store.write_json(f"weekly_plans/{monday}.json", plan)
        self._export_plan_view()
        self.episodic.log_user_event("plan_manual_edit", {"slot_id": slot_id, "task": task})
        self._set_state(weekly_paused_on=str(clock.today()))
        return "Plan updated. Weekly planning is paused until tomorrow. " + (self.make_todo("plan_modified") if day == str(clock.today()) else "")

    # ---- user edits to today's todo (stored; original kept for the end-of-day comparison) ----
    def _todo_or_raise(self) -> dict:
        todo = retrieval.get_todo()
        if not todo:
            raise ValidationError("There is no todo list for today.")
        return todo

    def todo_add(self, details: str, priority: str = "medium", time_slot: str = "18:00-19:00") -> str:
        todo = self._todo_or_raise()
        item = validate_todo_items([{"details": details, "priority": priority, "time_slot": time_slot}])[0]
        n = max([int(t["id"][1:]) for t in todo["items"]] + [0]) + 1
        todo["items"].append({"id": f"T{n}", **item, "completed": False, "project_id": None, "module_id": None, "source": "user"})
        store.write_json(f"todos/{clock.today()}.json", todo)
        self.episodic.log_user_event("todo_add", {"id": f"T{n}", "details": details})
        return f"Added T{n}."

    def todo_edit(self, task_id: str, **fields) -> str:
        todo = self._todo_or_raise()
        t = next((x for x in todo["items"] if x["id"] == task_id), None)
        if not t:
            return f"No task {task_id}."
        merged = validate_todo_items([{**t, **{k: v for k, v in fields.items() if v is not None}}])[0]
        t.update(details=merged["details"], priority=merged["priority"], time_slot=merged["time_slot"])
        store.write_json(f"todos/{clock.today()}.json", todo)
        self.episodic.log_user_event("todo_edit", {"id": task_id, **fields})
        return f"Updated {task_id}."

    def todo_delete(self, task_id: str) -> str:
        todo = self._todo_or_raise()
        before = len(todo["items"])
        todo["items"] = [x for x in todo["items"] if x["id"] != task_id]
        if len(todo["items"]) == before:
            return f"No task {task_id}."
        store.write_json(f"todos/{clock.today()}.json", todo)
        self.episodic.log_user_event("todo_delete", {"id": task_id})
        return f"Deleted {task_id}."

    def todo_complete(self, task_id: str, done: bool = True) -> str:
        todo = self._todo_or_raise()
        t = next((x for x in todo["items"] if x["id"] == task_id), None)
        if not t:
            return f"No task {task_id}."
        t["completed"] = done
        store.write_json(f"todos/{clock.today()}.json", todo)
        self.episodic.log_user_event("todo_complete", {"id": task_id, "done": done})
        return f"{task_id} marked {'done' if done else 'not done'}."

    # ================================================================== reminders
    def reminder_add(self, title: str, remind_at: str, description: str = "") -> str:
        """Add a reminder for a demo, meeting, seminar, etc."""
        from core import reminders
        r = reminders.add(title, remind_at, description)
        self.episodic.log_user_event("reminder_added", {"id": r["id"], "title": r["title"], "remind_at": r["remind_at"]})
        return f"Reminder {r['id']} added: '{r['title']}' at {r['remind_at']}."

    def reminder_list(self, include_completed: bool = False) -> list:
        from core import reminders
        return reminders.list_all(include_completed)

    def reminder_done(self, reminder_id: str) -> str:
        from core import reminders
        ok = reminders.mark_done(reminder_id)
        if ok:
            self.episodic.log_user_event("reminder_completed", {"id": reminder_id})
            return f"Reminder {reminder_id} marked done."
        return f"No reminder '{reminder_id}'."

    def reminder_delete(self, reminder_id: str) -> str:
        from core import reminders
        ok = reminders.delete(reminder_id)
        if ok:
            self.episodic.log_user_event("reminder_deleted", {"id": reminder_id})
            return f"Reminder {reminder_id} deleted."
        return f"No reminder '{reminder_id}'."

    # ================================================================== daily cycle
    def run_daily_cycle(self) -> list[str]:
        """Everything that should happen when the app starts / a new day begins, in the order the plan gives."""
        msgs = []
        if not retrieval.get_current_schedule():
            msgs.append("Schedule: " + self.ensure_schedule())
        if retrieval.get_current_schedule():
            msgs += self.plan_pending_projects()
            if self._weekly_plan_needed():
                msgs.append("Weekly plan: " + self.make_weekly_plan("auto"))
            elif not retrieval.get_todo():
                msgs.append("Todo: " + self.make_todo("daily"))
        return msgs

    # ================================================================== end of day / week
    @staticmethod
    def _diff(original: list, final: list) -> dict:
        orig = {t["id"]: t for t in original}
        fin = {t["id"]: t for t in final}
        changed = [i for i in orig if i in fin and any(orig[i][k] != fin[i][k] for k in ("details", "priority", "time_slot"))]
        return {"generated": len(orig), "completed": sum(1 for t in final if t["completed"]),
                "added_by_user": sum(1 for t in final if t["id"] not in orig),
                "deleted_by_user": sum(1 for i in orig if i not in fin), "modified_by_user": len(changed)}

    def end_of_day(self) -> list[str]:
        """Archive original vs modified todo, log work time, reschedule leftovers, maybe run the weekly synthesis."""
        today = clock.today()
        todo = retrieval.get_todo(today)
        if not todo:
            return ["No todo list today, nothing to close."]
        diff = self._diff(todo["original"], todo["items"])
        store.write_json(f"todos/archive/{today}.json", {"date": str(today), "original": todo["original"],
                                                         "final": todo["items"], "diff": diff})
        progress = store.read_json("projects/progress.json", {}) or {}
        log = store.read_json("projects/time_log.json", {}) or {}
        leftovers = []
        for t in todo["items"]:
            if t["completed"] and t.get("project_id"):       # tracked work time -> pace reference + remaining module hours
                h = _hours(t["time_slot"])
                progress.setdefault(t["project_id"], {}).setdefault(t["module_id"], 0)
                progress[t["project_id"]][t["module_id"]] += h
                rec = log.setdefault(t["project_id"], {"hours": 0, "dates": []})
                rec["hours"] += h
                rec["dates"] = sorted(set(rec["dates"]) | {str(today)})
            elif not t["completed"]:
                leftovers.append({k: t.get(k) for k in ("details", "project_id", "module_id", "time_slot")})
        store.write_json("projects/progress.json", progress)
        store.write_json("projects/time_log.json", log)
        msgs = [f"Day closed: {diff['completed']}/{diff['generated']} planned tasks done."]
        differs = any(diff[k] for k in ("added_by_user", "deleted_by_user", "modified_by_user")) or bool(leftovers)
        if differs:  # todo looks different from what was generated -> weekly plan remade from tomorrow on
            msgs.append("Reschedule: " + self.make_weekly_plan("end_of_day_diff", leftovers, plan_from=today + timedelta(days=1)))
        if self._synthesis_due():
            msgs.append("Weekly learning: " + self.weekly_synthesis())
        return msgs

    def _synthesis_due(self) -> bool:
        last = self._state().get("last_synthesis")
        week_end = clock.today().weekday() == CFG.synthesis_weekday
        overdue = bool(last) and (clock.today() - date.fromisoformat(last)).days >= 7
        spare = Limits().d["llm_calls"] < CFG.synthesis_max_llm_calls_today   # "hasn't used the limit for the day"
        return (week_end or overdue) and spare and last != str(clock.today())

    def weekly_synthesis(self) -> str:
        """Compare generated vs user-modified schedules/plans/todos of the last 7 days and learn from the differences."""
        today = clock.today()
        days, blocks = [], {"morning": [0, 0], "afternoon": [0, 0], "evening": [0, 0]}   # [done, total]
        manual = {"schedule_manual_edit": 0, "plan_manual_edit": 0, "project_plan_manual": 0}
        for i in range(7):
            d = today - timedelta(days=i)
            arc = store.read_json(f"todos/archive/{d}.json")
            if arc:
                days.append({"date": str(d), **arc["diff"]})
                for t in arc["final"]:
                    hour = int(t["time_slot"][:2]) if t["time_slot"][:2].isdigit() else 0   # hand-edited slot may be malformed
                    b = "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"
                    blocks[b][1] += 1
                    blocks[b][0] += t["completed"]
            for ev in self.episodic.read(d)["user_events"]:
                if ev["kind"] in manual:
                    manual[ev["kind"]] += 1
        refs = {r["project_id"] for r in retrieval.get_project_references()}
        log = store.read_json("projects/time_log.json", {}) or {}
        candidates = [{"project_id": p["id"], "title": p["title"], "actual_hours": log[p["id"]]["hours"],
                       "planned_hours": (retrieval.get_project_plan(p["id"]) or {}).get("total_hours")}
                      for p in retrieval.get_projects().values()
                      if p["id"] in log and p["id"] not in refs and p["deadline"] and p["deadline"] < str(today)]
        summary = {"days": days, "completed_vs_total_by_time_of_day": blocks, "manual_edits": manual}
        res = self._run("synthesis", SYNTHESIS, {"summary": summary, "reference_candidates": candidates})
        if res.ok:
            self._set_state(last_synthesis=str(today))
        return res.message
