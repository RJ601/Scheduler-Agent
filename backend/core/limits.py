"""
limits.py - per-day limits from the plan, persisted in data/limits/<day>.json.

Resets automatically because each day has its own file. Counters are consumed only
when an action COMMITS (a failed/aborted action does not use up the user's budget),
but failed attempts are counted separately so a broken action cannot loop forever
and burn the free API quota.
"""
from __future__ import annotations

from config import CFG
from core import clock, store
from core.errors import LimitReached

RESET_NOTE = f"Daily limits reset at midnight ({CFG.timezone})."


class Limits:
    def __init__(self, day=None):
        self.day = str(day or clock.today())
        self.rel = f"limits/{self.day}.json"
        self.d = store.read_json(self.rel, {"schedules": 0, "project_plans": 0,
                                            "weekly_plans": {}, "failed": {}, "llm_calls": 0})

    def _load(self):
        self.d = store.read_json(self.rel, self.d)

    def _save(self):
        store.write_json(self.rel, self.d)

    # ---- project plan cap differs on the very first day ----
    def project_plan_cap(self) -> int:
        first = (store.read_json("state.json", {}) or {}).get("first_run_date")
        return CFG.max_project_plans_first_day if first == self.day else CFG.max_project_plans_per_day

    # ---- checks (raise LimitReached with a friendly message) ----
    def check(self, kind: str, reason: str = "") -> None:
        if CFG.daily_ai_action_budget is not None:
            return
        if self.d["failed"].get(kind, 0) >= CFG.max_failed_attempts_per_kind:
            raise LimitReached(f"'{kind}' failed {CFG.max_failed_attempts_per_kind} times today, so I'm pausing it. {RESET_NOTE}")
        if kind == "schedule" and self.d["schedules"] >= CFG.max_schedules_per_day:
            raise LimitReached(f"You've used all {CFG.max_schedules_per_day} schedule generations today. {RESET_NOTE}")
        if kind == "project_plan" and self.d["project_plans"] >= self.project_plan_cap():
            raise LimitReached(f"You've used all {self.project_plan_cap()} project plans for today. {RESET_NOTE}")
        if kind == "weekly_plan":
            if self.weekly_paused():
                raise LimitReached("Weekly planning is paused for today because the schedule or a plan was edited by hand. "
                                   "It resumes tomorrow.")
            cap = CFG.weekly_plan_caps.get(reason, 0)
            if self.d["weekly_plans"].get(reason, 0) >= cap:
                raise LimitReached(f"The weekly-plan limit for '{reason}' is used up today ({cap}). {RESET_NOTE}")

    # ---- consumption ----
    def consume(self, kind: str, reason: str = "") -> None:
        self._load()  # another Limits instance (LLM client) may have written llm_calls meanwhile
        if kind == "schedule":
            self.d["schedules"] += 1
        elif kind == "project_plan":
            self.d["project_plans"] += 1
        elif kind == "weekly_plan":
            self.d["weekly_plans"][reason] = self.d["weekly_plans"].get(reason, 0) + 1
        self._save()

    def record_failure(self, kind: str) -> None:
        self._load()
        self.d["failed"][kind] = self.d["failed"].get(kind, 0) + 1
        self._save()

    def record_llm_call(self) -> None:
        self._load()
        self.d["llm_calls"] += 1
        self._save()

    def remaining_ai_actions(self) -> int:
        return max(0, CFG.daily_ai_action_budget - self.d.get("ai_actions", 0))

    def record_ai_action(self) -> None:
        self._load()
        self.d["ai_actions"] = self.d.get("ai_actions", 0) + 1
        self._save()

    # ---- weekly-plan pause (after manual edits to schedule / plans) ----
    def weekly_paused(self) -> bool:
        return (store.read_json("state.json", {}) or {}).get("weekly_paused_on") == self.day

    def weekly_plans_made_today(self) -> int:
        return sum(self.d["weekly_plans"].values())

    def summary(self) -> dict:
        return {"day": self.day, **self.d, "project_plan_cap": self.project_plan_cap(),
                "weekly_paused": self.weekly_paused()}
