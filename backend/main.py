#!/usr/bin/env python3
"""
main.py - command-line front end (the real frontend will call the same App methods).

Typical first run:
    python main.py signup                      # hobbies, routines, courses, constraints
    python main.py start                       # schedule -> project plans -> weekly plan -> today's todo
Add --mock before the command to run without Gemini (offline demo).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from core import prompts

from config import CFG


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Personal scheduler + planner agent")
    ap.add_argument("--mock", action="store_true", help="use the offline mock LLM instead of Gemini")
    ap.add_argument("--data-dir", help="folder for all stored data (default ./data)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("signup", help="enter hobbies / routines / courses / constraints (or --traits file.json)").add_argument("--traits")

    s = sub.add_parser("settings", help="change your profile later, then optionally reschedule")
    s.add_argument("op", choices=["show", "set", "add-update", "remove-update"])
    s.add_argument("args", nargs="*", help="set: FIELD VALUE | add-update: TEXT | remove-update: ID")
    s.add_argument("--until", help="add-update: last day this note applies (YYYY-MM-DD)")
    s.add_argument("--reschedule", action="store_true", help="rebuild the schedule right after the change")
    s.add_argument("--feedback", default="", help="extra instruction for the reschedule")
    sub.add_parser("start", help="run the daily cycle (first run builds everything)")
    s = sub.add_parser("import-template"); s.add_argument("path"); s.add_argument("--rating", type=int)
    s = sub.add_parser("reschedule"); s.add_argument("--feedback", default="")
    s = sub.add_parser("rate-schedule"); s.add_argument("rating", type=int)
    sub.add_parser("sync-schedule", help="read manual edits from the Excel workbook")
    s = sub.add_parser("add-project"); s.add_argument("--title", required=True); s.add_argument("--text", default="")
    s.add_argument("--deadline"); s.add_argument("--attach", nargs="*", default=[]); s.add_argument("--manual", action="store_true")
    s = sub.add_parser("simulate-announcement", help="pretend a Classroom announcement arrived")
    s.add_argument("--title", required=True); s.add_argument("--text", default=""); s.add_argument("--deadline"); s.add_argument("--attach", nargs="*", default=[])
    sub.add_parser("poll-classroom", help="fetch new assignments from Google Classroom")
    s = sub.add_parser("plan"); s.add_argument("project_id"); s.add_argument("--manual", help="modules.json written by you (no AI)")
    sub.add_parser("replan", help="rebuild today's todo from the current weekly plan")
    s = sub.add_parser("edit-plan"); s.add_argument("slot_id"); s.add_argument("--task"); s.add_argument("--details")
    s = sub.add_parser("todo"); s.add_argument("op", choices=["add", "edit", "delete", "done", "undone"]); s.add_argument("--id")
    s.add_argument("--details"); s.add_argument("--priority"); s.add_argument("--slot")
    sub.add_parser("end-of-day")
    sub.add_parser("synthesize")
    s = sub.add_parser("delete-plan"); s.add_argument("project_id"); s.add_argument("--yes", action="store_true", help="I consent")
    s = sub.add_parser("reminder", help="add/list/done/delete reminders for demos, meetings, seminars")
    s.add_argument("op", choices=["add", "list", "done", "delete"])
    s.add_argument("--title")
    s.add_argument("--time", help="remind time: 'YYYY-MM-DD HH:MM' or 'HH:MM'")
    s.add_argument("--desc", default="", help="optional description")
    s.add_argument("--id", help="reminder ID (for done/delete)")
    s.add_argument("--all", action="store_true", help="include completed in list")
    s = sub.add_parser("show"); s.add_argument("what", choices=["schedule", "template", "plan", "weeks", "projects", "plans", "references",
                                                                 "traits", "todo", "episodic", "task", "slot", "deadline", "limits", "deletable", "reminders"])
    s.add_argument("arg", nargs="?")
    return ap


def _signup_interactive() -> dict:
    print("Tell me about yourself (press Enter to skip any optional question).")
    hobbies = [h.strip() for h in input("Hobbies [Optional - press Enter to skip] (comma separated): ").split(",") if h.strip()]
    constraints = input("Constraints [Optional - press Enter to skip] (e.g. 'no work after 23:00, Friday prayers'): ").strip()
    prefs = input("Preferences [Optional - press Enter to skip] (e.g. 'study best at night'): ").strip()
    courses = []
    from core import timetable
    tt_file = timetable.find_timetable_file()
    if tt_file:
        courses = timetable.prompt_timetable_courses(tt_file)

    if not courses:
        print("Courses with timings, one per line as: Name,Day,HH:MM,HH:MM  (press Enter to finish / skip)")
        while (line := input("> ").strip()):
            parts = [x.strip() for x in line.split(",")]
            if len(parts) == 4:
                n, d, a, b = parts
                day_norm = timetable.DAYS_MAP.get(d.lower(), d.capitalize()[:3])
                courses.append({"name": n, "day": day_norm, "start": a, "end": b})
    return {"hobbies": hobbies, "routines": "", "courses": courses, "constraints": constraints, "preferences": prefs}


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    if a.data_dir:
        CFG.data_dir = Path(a.data_dir)
    # imported after CFG is final so every module sees the right data folder
    import retrieval
    from core import prompts
    from core.llm_client import LLMClient, MockLLM
    from orchestrator import App

    app = App(MockLLM() if a.mock else LLMClient())
    say = lambda m: print(m if isinstance(m, str) else "\n".join(m))
    dump = lambda o: print(json.dumps(o, indent=2, ensure_ascii=False, default=str))

    if a.cmd == "signup":
        say(app.signup(json.loads(Path(a.traits).read_text()) if a.traits else _signup_interactive()))
    elif a.cmd == "settings":
        if a.op == "show":
            dump(retrieval.get_user_traits())
        else:
            if a.op == "set": say(app.settings_set(a.args[0], " ".join(a.args[1:])))
            elif a.op == "add-update": say(app.add_update(" ".join(a.args), a.until))
            else: say(app.remove_update(a.args[0]))
            if a.reschedule:                      # apply the change straight away
                say(app.reschedule(a.feedback))
    elif a.cmd == "start":
        say(app.run_daily_cycle() or "Nothing to do right now.")
    elif a.cmd == "import-template":
        say(app.import_template(a.path, a.rating))
    elif a.cmd == "reschedule":
        say(app.reschedule(a.feedback))
    elif a.cmd == "rate-schedule":
        say(app.rate_schedule(a.rating))
    elif a.cmd == "sync-schedule":
        say(app.sync_schedule_edits())
    elif a.cmd in ("add-project", "simulate-announcement"):
        p = app.ingest_project(a.title, a.text, a.deadline, a.attach, source="user" if a.cmd == "add-project" else "gcr-simulated",
                               gcr_id=None, plan_mode="manual" if getattr(a, "manual", False) else "ai")
        say("Already stored." if p is None else f"Stored as {p['id']} (planned next day unless urgent).")
        if p:
            say(app.handle_urgent(p) or "")
    elif a.cmd == "poll-classroom":
        from integrations import classroom
        seen = set(app._state().get("seen_gcr_ids", []))
        new = classroom.fetch_new(seen)
        for item in new:
            p = app.ingest_project(item["title"], item["text"], item["deadline"], item["attachments"], source="gcr", gcr_id=item["gcr_id"])
            seen.add(item["gcr_id"])
            if p:
                say(f"New: {p['title']}")
                say(app.handle_urgent(p) or "")
        app._set_state(seen_gcr_ids=sorted(seen))
        say(f"{len(new)} new item(s).")
    elif a.cmd == "plan":
        say(app.plan_project_manual(a.project_id, json.loads(Path(a.manual).read_text())) if a.manual else app._plan_ai(a.project_id).message)
    elif a.cmd == "replan":
        say(app.replan())
    elif a.cmd == "edit-plan":
        say(app.edit_plan_slot(a.slot_id, a.task, a.details))
    elif a.cmd == "todo":
        if a.op == "add": say(app.todo_add(a.details, a.priority or "medium", a.slot or "18:00-19:00"))
        elif a.op == "edit": say(app.todo_edit(a.id, details=a.details, priority=a.priority, time_slot=a.slot))
        elif a.op == "delete": say(app.todo_delete(a.id))
        else: say(app.todo_complete(a.id, a.op == "done"))
    elif a.cmd == "end-of-day":
        say(app.end_of_day())
    elif a.cmd == "synthesize":
        say(app.weekly_synthesis())
    elif a.cmd == "delete-plan":
        say(app.delete_project_plan(a.project_id, a.yes))
    elif a.cmd == "reminder":
        if a.op == "add":
            if not a.title or not a.time:
                say("Both --title and --time are required to add a reminder.")
            else:
                say(app.reminder_add(a.title, a.time, a.desc))
        elif a.op == "list":
            dump(app.reminder_list(include_completed=a.all))
        elif a.op == "done":
            say(app.reminder_done(a.id) if a.id else "Please provide --id of the reminder.")
        elif a.op == "delete":
            say(app.reminder_delete(a.id) if a.id else "Please provide --id of the reminder.")
    elif a.cmd == "show":
        from core.limits import Limits
        getters = {"schedule": retrieval.get_current_schedule, "template": retrieval.get_template_schedule,
                   "plan": retrieval.get_this_week_plan, "weeks": retrieval.get_all_week_plans,
                   "projects": retrieval.get_current_projects, "plans": retrieval.get_current_project_plans,
                   "references": retrieval.get_project_references, "traits": retrieval.get_user_traits,
                   "todo": retrieval.get_todo, "episodic": retrieval.get_episodic, "limits": lambda: Limits().summary(),
                   "deletable": app.deletable_plans, "reminders": retrieval.get_reminders}
        if a.what == "task": dump(retrieval.get_todo_task(a.arg))                # click a todo task
        elif a.what == "slot": dump(retrieval.get_plan_slot(a.arg))               # click a weekly-plan task
        elif a.what == "deadline": dump(retrieval.get_deadline_plan(a.arg))       # click a deadline
        else: dump(getters[a.what]())
    return 0


if __name__ == "__main__":
    sys.exit(main())
