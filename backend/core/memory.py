"""
memory.py - the two memories the plan asks for.

WorkingMemory  : lives only while ONE action runs. Holds every LLM request/response,
                 tool call/result and error of that action, plus the loop counters.
                 When the action ends it is evicted to episodic memory and reset.
EpisodicMemory : one JSON file per day (data/episodic/YYYY-MM-DD.json) holding the whole
                 trajectory of that day: finished actions (with everything above) and
                 user modifications.
"""
from __future__ import annotations

import json

from config import CFG
from core import clock, store


class WorkingMemory:
    def __init__(self, action_id: str, action_type: str):
        self.action_id = action_id
        self.action_type = action_type
        self.entries: list[dict] = []
        self.llm_calls = 0          # agent steps taken (loop check: max 4)
        self.tool_calls = 0         # tool attempts, including rejected ones (loop check: max 4)
        self.tool_streak: list[str] = []  # tool names in call order, for the "twice in a row" rule

    def add(self, kind: str, **data) -> None:
        self.entries.append({"t": clock.stamp(), "kind": kind, **data})

    def history_text(self, max_chars: int = 12_000) -> str:
        """
        Compact transcript fed back to the LLM on its next step. Big tool arguments
        are elided (the LLM already knows what it sent) to save tokens.
        """
        lines = []
        for e in self.entries:
            if e["kind"] == "llm_response":
                r = e["response"]
                if r.get("action") == "call_tool":
                    size = len(json.dumps(r.get("args", {})))
                    lines.append(f"YOU_CALLED {r['tool']} (args omitted, {size} chars)")
                else:
                    lines.append("YOU_CLOSED")
            elif e["kind"] == "tool_result":
                lines.append("TOOL_RESULT " + json.dumps(e["result"], default=str)[:1500])
        return "\n".join(lines)[-max_chars:]

    def to_record(self, status: str, message: str) -> dict:
        """Serialise for the episodic file, truncating giant prompts."""
        entries = []
        for e in self.entries:
            e = dict(e)
            if "prompt" in e and len(e["prompt"]) > CFG.episodic_prompt_chars:
                e["prompt"] = e["prompt"][: CFG.episodic_prompt_chars] + "...[truncated]"
            entries.append(e)
        return {"action_id": self.action_id, "type": self.action_type, "status": status,
                "message": message, "llm_calls": self.llm_calls, "tool_calls": self.tool_calls,
                "entries": entries}

    def reset(self) -> None:
        self.entries, self.llm_calls, self.tool_calls, self.tool_streak = [], 0, 0, []


class EpisodicMemory:
    @staticmethod
    def _rel(day) -> str:
        return f"episodic/{day}.json"

    def read(self, day=None) -> dict:
        day = day or clock.today()
        return store.read_json(self._rel(day), {"date": str(day), "actions": [], "user_events": []})

    def append_action(self, record: dict) -> None:
        day = clock.today()
        doc = self.read(day)
        record["ended_at"] = clock.stamp()
        doc["actions"].append(record)
        store.write_json(self._rel(day), doc)

    def log_user_event(self, kind: str, details: dict) -> None:
        """User modifications (manual schedule edit, todo edit, ...) belong to the day's trajectory too."""
        day = clock.today()
        doc = self.read(day)
        doc["user_events"].append({"t": clock.stamp(), "kind": kind, "details": details})
        store.write_json(self._rel(day), doc)

    def log_llm_exchange(self, action_id: str, action_type: str, step: int, prompt: str, response) -> None:
        """
        Append ONE exact exchange with the LLM to data/episodic/<day>_llm_log.txt.
        Plain text (not JSON) on purpose: the prompt keeps its real line breaks, so you can
        copy it straight into Gemini AI Studio and compare the answers.
        `response` is the parsed reply (dict) or an "ERROR: ..." string if every model failed.
        """
        import json  # local import: only needed here
        path = store.data_path(f"episodic/{clock.today()}_llm_log.txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        body = response if isinstance(response, str) else json.dumps(response, indent=2, ensure_ascii=False)
        with open(path, "a", encoding="utf-8") as f:  # "a" = append, never overwrites earlier exchanges
            f.write(f"===== {clock.stamp()} | {action_type} | {action_id} | step {step} =====\n"
                    f"--- PROMPT SENT TO LLM ---\n{prompt}\n"
                    f"--- RESPONSE FROM LLM ---\n{body}\n\n")
