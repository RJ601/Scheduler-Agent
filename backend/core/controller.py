"""
controller.py - runs ONE action (create a schedule, plan a project, make a weekly plan...)
under all the safety rules from the plan:

  * Loop check      : max 4 LLM calls and 4 tool calls per action.
  * Tool-use limit  : the same tool may not be called more than twice in a row.
  * Tool validation : tool must exist, be allowed for this action, have correct arguments,
                      pass its precondition, and the environment must be unchanged (stale check).
  * Close action    : the LLM may close the action; the CODE then verifies the work is really
                      done. If not, nothing is saved and the user is told why.
  * Memory          : every step goes to working memory; at the end it is evicted to the day's
                      episodic file and the counters reset.
  * Staging         : tools only write to a staging folder; it is committed ONLY on a verified close.

The LLM talks in a tiny JSON protocol (see prompts/agent_protocol.md):
   {"action": "call_tool", "tool": "...", "args": {...}}   or   {"action": "close", "message": "..."}
"""
from __future__ import annotations

import json
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from config import CFG
from core import clock, prompts, store, tools as tool_registry
from core.errors import (ActionAborted, AllFallbacksExhausted, LimitReached, StalePreconditionError, ToolError,
                         ToolValidationError, ValidationError)
from core.memory import EpisodicMemory, WorkingMemory
from core.validation import validate_agent_step


@dataclass
class ActionSpec:
    """Everything that defines one kind of action."""
    type: str                                     # e.g. "create_schedule"
    tools: list[str]                              # tool names the LLM may use in this action
    prompt_name: str                              # file in prompts/
    build_context: Callable[["ActionContext"], dict]   # facts given to the LLM (also fed to MockLLM)
    verify: Callable[["ActionContext"], tuple[bool, str]]  # code-side proof that the task is really done
    depends_on: Callable[["ActionContext"], list[str]]     # live files this action's result depends on


@dataclass
class ActionContext:
    action_id: str
    action_type: str
    day: Any                                      # datetime.date
    params: dict
    staging: store.Staging
    memory: WorkingMemory
    services: dict                                # e.g. {"plan_project": callable} for nested actions
    context: dict = field(default_factory=dict)
    baseline: str = ""                            # fingerprint of depends_on at start / last refresh

    @property
    def plan_start(self):
        """First date a weekly-plan action may change (end-of-day remakes start from tomorrow)."""
        from datetime import date
        return date.fromisoformat(self.params["plan_from"]) if self.params.get("plan_from") else self.day

    def read(self, rel: str, default=None):
        """Read a JSON file, preferring what this action has staged (so tools see each other's work)."""
        if self.staging.has(rel):
            return self.staging.read_json(rel, default)
        return store.read_json(rel, default)


@dataclass
class ActionResult:
    ok: bool
    status: str            # "completed" | "aborted"
    message: str           # human-friendly text for the user
    action_id: str = ""
    outputs: dict = field(default_factory=dict)


class ActionController:
    def __init__(self, llm, services: dict | None = None):
        self.llm = llm
        self.services = services if services is not None else {}
        self.episodic = EpisodicMemory()

    # ------------------------------------------------------------------ public
    def run(self, spec: ActionSpec, params: dict) -> ActionResult:
        day = clock.today()
        action_id = f"{day}_{spec.type}_{uuid.uuid4().hex[:6]}"
        ctx = ActionContext(action_id, spec.type, day, params, store.Staging(action_id),
                            WorkingMemory(action_id, spec.type), self.services)
        status, message, ok = "aborted", "", False
        try:
            ctx.context = spec.build_context(ctx)
            ctx.baseline = store.fingerprint(spec.depends_on(ctx))
            message = self._loop(spec, ctx)
            ctx.staging.commit()            # only reached after a VERIFIED close
            status, ok = "completed", True
        except LimitReached as e:
            ctx.staging.discard()
            message = str(e)
            ctx.memory.add("aborted", reason="daily_llm_budget")
        except ActionAborted as a:
            ctx.staging.discard()           # incomplete work is never saved
            message = a.user_message
            ctx.memory.add("aborted", reason=a.reason)
        except Exception as e:              # any unexpected bug: fail gracefully, log full traceback
            ctx.staging.discard()
            message = "Something unexpected went wrong, so I stopped without saving anything."
            ctx.memory.add("crash", error=repr(e), traceback=traceback.format_exc())
        finally:
            ctx.staging.discard()           # no-op if already committed/discarded
            self.episodic.append_action(ctx.memory.to_record(status, message))  # evict to episodic memory
            ctx.memory.reset()                                                  # loops reset for next action
        return ActionResult(ok, status, message, action_id)

    # ------------------------------------------------------------------ the loop
    def _loop(self, spec: ActionSpec, ctx: ActionContext) -> str:
        wm = ctx.memory
        while True:
            if wm.llm_calls >= CFG.max_llm_calls_per_action:
                raise ActionAborted("llm_call_limit", f"I hit the limit of {CFG.max_llm_calls_per_action} AI calls "
                                    "for this task without finishing it. Nothing was saved.")
            prompt = self._build_prompt(spec, ctx)
            wm.add("llm_request", prompt=prompt)
            try:
                step = self.llm.generate_json(prompt, validator=validate_agent_step, task=spec.type)
            except AllFallbacksExhausted as e:
                # Log the failed exchange too, so you can see which prompt got no answer.
                self.episodic.log_llm_exchange(ctx.action_id, spec.type, wm.llm_calls + 1, prompt, f"ERROR: {e.user_message}")
                raise ActionAborted("llm_unavailable", e.user_message)
            wm.llm_calls += 1
            wm.add("llm_response", response=step)
            # Save the exact prompt and the reply for this step in the separate LLM log.
            self.episodic.log_llm_exchange(ctx.action_id, spec.type, wm.llm_calls, prompt, step)

            if step["action"] == "close":
                ok, reason = spec.verify(ctx)       # never trust the LLM's claim of success
                wm.add("close_check", ok=ok, reason=reason)
                if ok:
                    return step.get("message") or "Done."
                raise ActionAborted("close_rejected", f"I couldn't finish this task ({reason}). Nothing was saved.")

            saved = self._run_tool(spec, ctx, step)
            if ctx.params.get("project_blocks_only") and step["tool"] == "create_weekly_plan_json" and saved:
                ok, reason = spec.verify(ctx)
                wm.add("close_check", ok=ok, reason=reason)
                if ok:
                    return "Weekly project blocks saved."
                raise ActionAborted("close_rejected", f"I couldn't finish this task ({reason}). Nothing was saved.")

    # ------------------------------------------------------------------ one tool call
    def _run_tool(self, spec: ActionSpec, ctx: ActionContext, step: dict) -> bool:
        wm = ctx.memory
        name, args = step["tool"], step["args"]
        if wm.tool_calls >= CFG.max_tool_calls_per_action:
            raise ActionAborted("tool_call_limit", f"I hit the limit of {CFG.max_tool_calls_per_action} tool calls "
                                "for this task without finishing it. Nothing was saved.")
        streak = wm.tool_streak[-CFG.max_same_tool_in_row:]
        if len(streak) == CFG.max_same_tool_in_row and all(t == name for t in streak):
            raise ActionAborted("tool_loop", f"The AI kept calling '{name}' repeatedly, so I stopped it. Nothing was saved.")
        wm.tool_calls += 1
        wm.tool_streak.append(name)
        wm.add("tool_call", tool=name, args=args)
        try:
            t = self._validate_tool(spec, name, args)
            self._check_fresh(spec, ctx)
            if t.precondition:
                t.precondition(ctx, args)
            result = {"ok": True, **t.fn(ctx, args)}
            if t.refreshes_fingerprint:            # this tool legitimately changed live data
                ctx.baseline = store.fingerprint(spec.depends_on(ctx))
        except StalePreconditionError:
            raise ActionAborted("stale", "Your data changed while I was working, so I stopped without saving anything. Please try again.")
        except (ToolError, ValidationError) as e:  # tool-level failure: tell the LLM, it may retry (within limits)
            result = {"ok": False, "error": str(e)}
        wm.add("tool_result", tool=name, result=result)
        return result["ok"]

    def _validate_tool(self, spec: ActionSpec, name: str, args: dict):
        if name not in tool_registry.REGISTRY:
            raise ToolValidationError(f"tool '{name}' does not exist. Available: {spec.tools}")
        if name not in spec.tools:
            raise ToolValidationError(f"tool '{name}' is not allowed in this task. Available: {spec.tools}")
        t = tool_registry.REGISTRY[name]
        tool_registry.check_args(t, args)
        return t

    def _check_fresh(self, spec: ActionSpec, ctx: ActionContext) -> None:
        """Stale-precondition check: did a user edit / another action change the files we depend on?"""
        if store.fingerprint(spec.depends_on(ctx)) != ctx.baseline:
            raise StalePreconditionError("environment changed since the action started")

    # ------------------------------------------------------------------ prompt assembly
    def _build_prompt(self, spec: ActionSpec, ctx: ActionContext) -> str:
        tools_text = "\n".join("- " + tool_registry.REGISTRY[n].signature() for n in spec.tools)
        protocol = prompts.render("agent_protocol", tools=tools_text, max_llm=CFG.max_llm_calls_per_action,
                                  max_tools=CFG.max_tool_calls_per_action, same_tool=CFG.max_same_tool_in_row)
        task = prompts.render(spec.prompt_name, context_json=json.dumps(ctx.context, default=str))
        history = ctx.memory.history_text() or "(nothing yet - this is your first step)"
        return f"{protocol}\n\n{task}\n\n=== ACTION HISTORY ===\n{history}\n"
