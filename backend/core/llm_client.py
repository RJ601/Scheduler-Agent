"""
llm_client.py - Gemini access with the fallback behaviour the plan asks for.

  * Transient error (5xx, timeout)  -> retry the same model with backoff, then fall back.
  * Quota error (429)               -> mark that model exhausted until its reset time, fall back.
  * Permanent error (400/401/403/404)-> fall back immediately.
  * Invalid / non-JSON / schema-failing reply -> re-ask (with the error attached) a few times.
  * Every model failed              -> raise AllFallbacksExhausted whose message says WHEN each
                                       model's limit resets.

Exhaustion is remembered in data/llm_status.json so it survives restarts.
MockLLM (bottom) has the same interface and is used by tests and `--mock`.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from config import CFG
from core import clock, store
from core.errors import AllFallbacksExhausted, ValidationError


# --------------------------------------------------------------------------- helpers
def classify_error(exc: Exception) -> tuple[str, datetime | None]:
    """Return ("quota"|"transient"|"permanent", reset_time_or_None) for any SDK exception."""
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    msg = str(exc).lower()
    if code == 429 or "resource_exhausted" in msg or "quota" in msg:
        now = clock.now()
        if "perday" in msg.replace(" ", "") or "per day" in msg:
            # Google's free-tier daily quota resets at midnight Pacific time.
            pt = now.astimezone(ZoneInfo("America/Los_Angeles"))
            reset = (pt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            return "quota", reset
        m = re.search(r"retry(?:delay)?\D{0,12}(\d+(?:\.\d+)?)\s*s", msg)  # "retry in 31.2s" / retryDelay: 31s
        secs = float(m.group(1)) if m else CFG.quota_default_reset_seconds
        return "quota", now + timedelta(seconds=secs)
    if code in (500, 502, 503, 504) or isinstance(exc, (TimeoutError, ConnectionError)) \
            or any(w in msg for w in ("timeout", "timed out", "unavailable", "overloaded")):
        return "transient", None
    return "permanent", None


def parse_json(text: str):
    """Parse a model reply as JSON, tolerating ```json fences."""
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError as e:
        raise ValidationError(f"reply was not valid JSON ({e.msg} at char {e.pos})")


# --------------------------------------------------------------------------- real client
class LLMClient:
    def __init__(self, api_key: str | None = None, models: list[str] | None = None, sleep=time.sleep):
        self.api_key = api_key or CFG.api_key
        self.models = models or CFG.models
        self._sleep = sleep          # injectable so tests do not really wait
        self._client = None

    # -- exhaustion bookkeeping (persisted) --
    def _status(self) -> dict:
        return store.read_json("llm_status.json", {}) or {}

    def _mark_exhausted(self, model: str, reset: datetime) -> None:
        s = self._status()
        s[model] = {"exhausted_until": reset.isoformat()}
        store.write_json("llm_status.json", s)

    def _reset_time(self, model: str) -> datetime | None:
        rec = self._status().get(model)
        if not rec:
            return None
        until = datetime.fromisoformat(rec["exhausted_until"])
        return until if until > clock.now() else None

    # -- raw call --
    def _call(self, model: str, prompt: str, system: str | None) -> str:
        if self._client is None:
            from google import genai  # imported lazily so the rest of the project works without it
            if not self.api_key:
                raise PermissionError("GEMINI_API_KEY is not set (put it in .env)")
            from google.genai import types
            # Retries are handled by generate_json.
            self._client = genai.Client(api_key=self.api_key, http_options=types.HttpOptions(
                retry_options=types.HttpRetryOptions(attempts=1)))
        from google.genai import types
        resp = self._client.models.generate_content(
            model=model, contents=prompt,
            config=types.GenerateContentConfig(system_instruction=system,
                                               response_mime_type="application/json",
                                               temperature=CFG.llm_temperature))
        return resp.text or ""

    # -- public API --
    def generate_json(self, prompt: str, validator=None, task: str = "", system: str | None = None, *, metered: bool = True):
        resets: dict[str, datetime] = {}
        last_problem = ""
        for model in self.models:
            reset = self._reset_time(model)
            if reset:                       # known to be exhausted: skip without wasting a call
                resets[model] = reset
                continue
            feedback, transient_tries, validation_tries = "", 0, 0
            while True:
                try:
                    text = self._call(model, prompt + feedback, system)
                except Exception as exc:    # classify every SDK failure
                    kind, reset = classify_error(exc)
                    if kind == "transient" and transient_tries < CFG.max_transient_retries:
                        transient_tries += 1
                        self._sleep(CFG.backoff_seconds * 2 ** (transient_tries - 1))
                        continue
                    if kind == "quota" and reset:
                        self._mark_exhausted(model, reset)
                        resets[model] = reset
                    last_problem = f"{model}: {kind} error ({str(exc)[:120]})"
                    break                   # -> next model in the chain
                if metered:
                    self._count_call()
                try:
                    data = parse_json(text)
                    return validator(data) if validator else data
                except ValidationError as ve:
                    if validation_tries < CFG.max_validation_retries:
                        validation_tries += 1
                        feedback = (f"\n\nYour previous reply was invalid: {ve}. "
                                    "Reply again with corrected JSON only.")
                        continue
                    last_problem = f"{model}: invalid replies ({ve})"
                    break
        raise AllFallbacksExhausted(self._exhausted_message(resets, last_problem))

    def _count_call(self) -> None:
        from core.limits import Limits  # local import avoids a circular import
        Limits().record_llm_call()

    @staticmethod
    def _exhausted_message(resets: dict, last_problem: str) -> str:
        if resets:
            lines = [f"  - {m}: available again around {t.astimezone(ZoneInfo(CFG.timezone)):%Y-%m-%d %H:%M}"
                     for m, t in resets.items()]
            return "All AI models are out of quota right now, so I stopped without saving anything.\n" + "\n".join(lines)
        return f"All AI models failed, so I stopped without saving anything. Last problem: {last_problem or 'unknown'}"


# --------------------------------------------------------------------------- mock client
class MockLLM:
    """
    Deterministic stand-in for Gemini. It reads the machine-readable block
    'CONTEXT_JSON: {...}' that every prompt contains and replies with a sensible
    tool call; once it sees a successful TOOL_RESULT in the history it closes.
    """

    def generate_json(self, prompt: str, validator=None, task: str = "", system: str | None = None, *, metered: bool = True):
        if task in ("project_estimates", "module_mapping"):
            ctx = json.loads(prompt.split("CONTEXT_JSON: ", 1)[1])
            if task == "project_estimates":
                data = {"estimates": [{"project_id": p["id"], "hours": 6} for p in ctx["projects"]]}
            else:
                data = {"allocations": []}
                remaining = {p["id"]: {m["id"]: m["minutes"] for m in p["modules"]} for p in ctx["projects"]}
                for slot in ctx["slots"]:
                    room = slot["minutes"]
                    for mid, minutes in remaining[slot["project_id"]].items():
                        used = min(minutes, room)
                        if used:
                            data["allocations"].append({"slot_id": slot["slot_id"], "module_id": mid, "minutes": used})
                            remaining[slot["project_id"]][mid] -= used
                            room -= used
            return validator(data) if validator else data
        if task == "reference_decision":
            ctx = json.loads(re.search(r"CONTEXT_JSON: (\{.*\})", prompt).group(1))
            refs = ctx["references"]
            data = {"keep": True, "reason": "Useful project example",
                    "replace_project_id": refs[0]["project_id"] if len(refs) >= CFG.max_references else None}
            return validator(data) if validator else data
        if 'TOOL_RESULT {"ok": true' in prompt:
            data = {"thought": "tool succeeded", "action": "close", "message": f"{task} done (mock)."}
        else:
            ctx = json.loads(re.search(r"CONTEXT_JSON: (\{.*\})", prompt).group(1))
            tool, args = getattr(self, f"_{task}")(ctx)
            data = {"thought": "mock plan", "action": "call_tool", "tool": tool, "args": args}
        MockLLM.calls = getattr(MockLLM, "calls", 0) + 1
        return validator(data) if validator else data

    # --- canned replies, one per action type ---
    def _create_schedule(self, ctx):
        slots = []
        for d in ["Mon", "Tue", "Wed", "Thu", "Fri"]:
            slots += [{"day": d, "start": "07:00", "end": "08:00", "activity": "Breakfast and prayer", "kind": "fixed"},
                      {"day": d, "start": "09:00", "end": "13:00", "activity": "Classes", "kind": "fixed"},
                      {"day": d, "start": "15:00", "end": "17:00", "activity": "Project work", "kind": "work"},
                      {"day": d, "start": "19:00", "end": "21:00", "activity": "Study block", "kind": "work"}]
        slots += [{"day": "Tue", "start": "17:30", "end": "17:50", "activity": "Miscellaneous", "kind": "misc"},
                  {"day": "Fri", "start": "17:30", "end": "17:50", "activity": "Miscellaneous", "kind": "misc"}]
        slots += [{"day": "Sat", "start": "10:00", "end": "13:00", "activity": "Project work", "kind": "work"},
                  {"day": "Sun", "start": "11:00", "end": "14:00", "activity": "Family time", "kind": "fixed"}]
        user = ctx["user"]["self_reported"]
        for course in [*user.get("courses", []), *user.get("job_slots", [])]:
            slots = [s for s in slots if not (s["day"] == course["day"] and
                     s["start"] < course["end"] and course["start"] < s["end"])]
            slots.append({"day": course["day"], "start": course["start"], "end": course["end"],
                          "activity": course["name"], "kind": "fixed"})
        if len([s for s in slots if s["kind"] == "misc"]) != 2:
            slots = [s for s in slots if s["kind"] != "misc"]
            for day in ("Tue", "Fri"):
                occupied = [(s["start"], s["end"]) for s in slots if s["day"] == day]
                for hour in range(23, 0, -1):
                    start, end = f"{hour:02d}:00", f"{hour:02d}:20"
                    if not any(a < end and start < b for a, b in occupied):
                        slots.append({"day": day, "start": start, "end": end, "activity": "Miscellaneous", "kind": "misc"})
                        break
        return "create_schedule_workbook", {"slots": slots}

    def _plan_project(self, ctx):
        p = ctx["project"]
        mods = [{"title": f"{p['title']} - {n}", "hours": h, "type": t, "description": f"{n} for {p['title']}",
                 "study_resources": ["Official documentation"] if t == "study" else []}
                for n, h, t in [("Understand requirements", 2, "study"), ("Design", 3, "work"),
                                ("Implement", 6, "work"), ("Test and submit", 2, "work")]]
        return "add_project_plan", {"project_id": p["id"], "modules": mods}

    def _create_weekly_plan(self, ctx):
        projects = [p for p in ctx["projects"] if p["modules"]]
        assignments = []
        leftovers = list(ctx["leftover_tasks"])
        for i, slot in enumerate(ctx["work_slots"]):
            task = next((t for t in leftovers if not t.get("project_id") or any(
                p["id"] == t["project_id"] and (not p["deadline"] or slot["date"] <= p["deadline"])
                and any(m["id"] == t.get("module_id") for m in p["modules"]) for p in projects)), None)
            if task:
                leftovers.remove(task)
                assignments.append({"slot_id": slot["slot_id"], "project_id": task.get("project_id"),
                                    "module_id": task.get("module_id"), "task": task["details"][:80],
                                    "details": task["details"], "carryover_id": task.get("carryover_id")})
                continue
            unplanned = next((p for p in ctx["unplanned_projects"] if not p["deadline"] or slot["date"] <= p["deadline"]), None)
            if unplanned and (not projects or i % 2 == 0):
                assignments.append({"slot_id": slot["slot_id"], "project_id": unplanned["id"], "module_id": None,
                                    "task": unplanned["title"], "details": ""})
                continue
            if not projects:
                courses = ctx["user"]["self_reported"].get("courses", [])
                subject = courses[i % len(courses)]["name"] if courses else "this week's coursework"
                assignments.append({"slot_id": slot["slot_id"], "project_id": None, "module_id": None,
                                    "task": f"Review {subject}", "details": "Review notes and write three practice questions."})
                continue
            p = projects[i % len(projects)]
            if p["deadline"] and slot["date"] > p["deadline"]:
                continue
            m = p["modules"][(i // len(projects)) % len(p["modules"])]
            assignments.append({"slot_id": slot["slot_id"], "project_id": p["id"], "module_id": m["id"],
                                "task": f"Work on: {m['title']}", "details": f"Spend this slot on '{m['title']}'."})
        return "create_weekly_plan_json", {"assignments": assignments}

    def _create_todo(self, ctx):
        items = [{"details": s["task"], "priority": "high" if i == 0 else "medium",
                  "time_slot": f"{s['start']}-{s['end']}", "plan_slot_id": s["slot_id"]}
                 for i, s in enumerate(ctx["today_slots"])]
        return "create_todo", {"items": items}

    def _synthesis(self, ctx):
        return "update_user_traits", {"preferences": ["Prefers evening study blocks (mock)"],
                                      "productivity_patterns": ["Completes more tasks in the evening (mock)"],
                                      "traits": ["Reschedules afternoon tasks often (mock)"],
                                      **({"project_work_style": ["Uses dedicated review modules"]} if ctx.get("new_project_references") else {})}
