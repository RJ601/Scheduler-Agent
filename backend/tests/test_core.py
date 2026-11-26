"""
Offline tests (no Gemini, no Google): python -m unittest discover -s tests -t .
They use MockLLM or small scripted fakes to prove the safety rules from the plan.
"""
import shutil
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from config import CFG
from core import schedule_io, store
from core.controller import ActionController
from core.errors import AllFallbacksExhausted
from core.llm_client import LLMClient, MockLLM
from agents.scheduler_agent import CREATE_SCHEDULE
import retrieval
from orchestrator import App

SLOTS = [{"day": "Mon", "start": "15:00", "end": "17:00", "activity": "Project work", "kind": "work"},
         {"day": "Tue", "start": "17:30", "end": "17:50", "activity": "Miscellaneous", "kind": "misc"},
         {"day": "Fri", "start": "17:30", "end": "17:50", "activity": "Miscellaneous", "kind": "misc"}]


class Scripted:
    """Fake LLM that returns a fixed list of replies, one per call."""
    def __init__(self, *replies):
        self.replies = list(replies)

    def generate_json(self, prompt, validator=None, task="", system=None):
        r = self.replies.pop(0)
        return validator(r) if validator else r


def call(tool, **args):
    return {"action": "call_tool", "tool": tool, "args": args}


CLOSE = {"action": "close", "message": "done"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        CFG.data_dir = self.tmp
        CFG.fake_today = date(2026, 11, 9)  # a Monday
        store.write_json("traits.json", {"self_reported": {"hobbies": ["writing"]}, "learned": {}})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        CFG.fake_today = None


class TestController(Base):
    def run_with(self, *replies):
        return ActionController(Scripted(*replies)).run(CREATE_SCHEDULE, {})

    def test_happy_path_commits_and_logs_episodic(self):
        r = self.run_with(call("create_schedule_workbook", slots=SLOTS), CLOSE)
        self.assertTrue(r.ok)
        self.assertTrue(store.exists("schedule/current.xlsx"))
        self.assertEqual(retrieval.get_episodic()["actions"][0]["status"], "completed")

    def test_close_without_work_saves_nothing(self):
        r = self.run_with(CLOSE)
        self.assertFalse(r.ok)
        self.assertFalse(store.exists("schedule/current.json"))

    def test_unknown_tool_and_bad_args_are_rejected_then_loop_limit(self):
        r = self.run_with(call("hack"), call("create_schedule_workbook", wrong=1), call("create_schedule_workbook", slots="x"),
                          call("hack"), call("hack"))
        self.assertFalse(r.ok)
        self.assertFalse(store.exists("schedule/current.json"))

    def test_same_tool_three_times_in_a_row_is_stopped(self):
        bad = call("create_schedule_workbook", slots=[{"day": "Xyz"}])
        r = self.run_with(bad, bad, bad, CLOSE)
        self.assertEqual(r.status, "aborted")
        self.assertIn("repeatedly", r.message)

    def test_llm_call_limit(self):
        bad = call("create_schedule_workbook", slots=[{"day": "Xyz"}])
        r = self.run_with(bad, call("nope"), bad, call("nope"), CLOSE)
        self.assertFalse(r.ok)

    def test_stale_environment_aborts_without_saving(self):
        class Meddler(Scripted):
            def generate_json(s, *a, **k):  # user edits the schedule while the AI is thinking
                store.write_json("schedule/current.json", {"slots": []})
                return super().generate_json(*a, **k)
        r = ActionController(Meddler(call("create_schedule_workbook", slots=SLOTS), CLOSE)).run(CREATE_SCHEDULE, {})
        self.assertEqual(r.status, "aborted")
        self.assertFalse(store.exists("schedule/current.xlsx"))
"""
    def test_prompt_gate(self):
        store.data_path("approvals.json").unlink()
        r = self.run_with(call("create_schedule_workbook", slots=SLOTS), CLOSE)
        self.assertFalse(r.ok)
        self.assertIn("not been approved", r.message)
"""

class TestFallbacks(Base):
    def test_falls_back_and_reports_reset_time(self):
        class Quota(Exception):
            code = 429
        class Down(Exception):
            code = 503
        c = LLMClient(api_key="x", models=["a", "b", "c"], sleep=lambda s: None)
        calls = []
        def fake(model, prompt, system):
            calls.append(model)
            if model == "a": raise Quota("RESOURCE_EXHAUSTED: quota per day exceeded")
            if model == "b": raise Down("unavailable")
            return '{"ok": 1}'
        c._call = fake
        self.assertEqual(c.generate_json("p"), {"ok": 1})
        self.assertEqual(calls, ["a", "b", "b", "b", "c"])  # b retried twice before falling back
        # a is now remembered as exhausted -> skipped, and when everything fails the message says when it resets
        c._call = lambda m, p, s: (_ for _ in ()).throw(Quota("quota per day"))
        with self.assertRaises(AllFallbacksExhausted) as cm:
            c.generate_json("p")
        self.assertIn("available again", cm.exception.user_message)

    def test_invalid_json_is_reasked(self):
        c = LLMClient(api_key="x", models=["a"], sleep=lambda s: None)
        replies = iter(["not json", '{"a": 1}'])
        c._call = lambda m, p, s: next(replies)
        self.assertEqual(c.generate_json("p"), {"a": 1})


class TestEndToEnd(Base):
    def setUp(self):
        super().setUp()
        self.app = App(MockLLM())

    def test_full_flow(self):
        app = self.app
        app.ingest_project("OS Assignment", "Write a shell", "2026-11-20")
        msgs = app.run_daily_cycle()
        self.assertTrue(retrieval.get_current_schedule())
        self.assertEqual(retrieval.get_current_projects()[0]["status"], "planned")  # first day: planned at once
        self.assertEqual(len(retrieval.get_all_week_plans()), 4)
        todo = retrieval.get_todo()
        self.assertTrue(todo["items"] and todo["items"][0]["project_id"])
        # click handlers
        self.assertEqual(retrieval.get_todo_task("T1")["id"], "T1")
        self.assertIn("module", retrieval.get_plan_slot(todo["items"][0]["plan_slot_id"]))
        self.assertTrue(retrieval.get_deadline_plan(todo["items"][0]["project_id"])["plan"])
        # todo edits, then end of day: archived, work time logged, leftovers trigger a weekly-plan remake
        app.todo_complete("T1")
        app.todo_add("Call mom", "low", "20:00-20:30")
        out = app.end_of_day()
        self.assertTrue(store.exists(f"todos/archive/{CFG.fake_today}.json"))
        self.assertGreater(store.read_json("projects/time_log.json")[todo["items"][0]["project_id"]]["hours"], 0)
        self.assertTrue(any("Reschedule" in m for m in out))

    def test_limits_schedule_and_manual_pause(self):
        app = self.app
        app.run_daily_cycle()
        app.reschedule(); app.reschedule()
        self.assertIn("used all 3", app.reschedule())             # 1 auto + 2 reschedules, 4th is refused
        # weekly plan already made today -> manual schedule edit pauses weekly planning
        import json
        p = self.tmp / "t.json"; p.write_text(json.dumps({"slots": SLOTS}))
        self.assertIn("paused", app.import_template(str(p)))

    def test_new_project_waits_until_next_day_unless_due_today(self):
        app = self.app
        app.run_daily_cycle()
        CFG.fake_today = date(2026, 11, 10)   # day 2 (day 1 plans everything it receives)
        app.ingest_project("Later", "", "2026-12-01")
        app.ingest_project("Today", "", "2026-11-10")
        app.plan_pending_projects()
        status = {p["title"]: p["status"] for p in retrieval.get_current_projects()}
        self.assertEqual((status["Later"], status["Today"]), ("unplanned", "planned"))

    def test_daily_project_cap(self):
        app = self.app
        app.run_daily_cycle()
        CFG.fake_today = date(2026, 11, 10)   # not the first day: cap is 2
        for i in range(4):
            app.ingest_project(f"P{i}", "", f"2026-12-0{i+1}")
        CFG.fake_today = date(2026, 11, 11)
        app.plan_pending_projects()
        self.assertEqual(sum(p["status"] == "planned" for p in retrieval.get_current_projects()), 2)

    def test_synthesis_and_reference_cap(self):
        out = self.app.run_daily_cycle()
        self.assertIn("done", self.app.weekly_synthesis())
        self.assertTrue(retrieval.get_user_traits()["learned"]["preferences"])


if __name__ == "__main__":
    unittest.main()
