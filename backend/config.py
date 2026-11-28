"""
config.py - every tunable value lives here, nowhere else.

Nothing in the rest of the code hard-codes a limit, a model name or a path:
it always reads CFG at call time.  That is what lets the tests point
CFG.data_dir at a temp folder and lets you change limits without touching logic.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent

# Optional: load GEMINI_API_KEY etc. from a .env file if python-dotenv is installed.
try:
    from dotenv import load_dotenv

    load_dotenv(Path(os.getenv("PAUSE_ENV_FILE", ROOT / ".env")))
except ImportError:  # python-dotenv is optional
    pass


def _models() -> list[str]:
    """Fallback chain of Gemini models, best first. Override with GEMINI_MODELS=a,b,c.
    Free-tier model names change over time, so check AI Studio and edit .env if needed."""
    raw = os.getenv("GEMINI_MODELS", "gemini-2.5-flash,gemini-2.5-flash-lite,gemini-2.0-flash")
    return [m.strip() for m in raw.split(",") if m.strip()]


@dataclass
class Config:
    # ---------- paths ----------
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("SCHEDULER_DATA_DIR", ROOT / "data")))
    prompts_dir: Path = ROOT / "prompts"
    credentials_file: Path = field(default_factory=lambda: Path(os.getenv("PAUSE_GOOGLE_CREDENTIALS", ROOT / "credentials.json")))  # Google OAuth client file (you already have it)
    token_file: Path = ROOT / "token.json"              # created on first Google login

    # ---------- LLM ----------
    api_key: Optional[str] = field(default_factory=lambda: os.getenv("GEMINI_API_KEY"))
    models: list[str] = field(default_factory=_models)
    llm_temperature: float = 0.3
    max_transient_retries: int = 2        # retries on the SAME model for 5xx / timeouts
    max_validation_retries: int = 2       # re-asks when the JSON reply fails validation
    backoff_seconds: float = 2.0          # 2s, 4s, ... between transient retries
    quota_default_reset_seconds: int = 60 # per-minute quota guess when the API gives no delay

    # ---------- time ----------
    timezone: str = "Asia/Karachi"
    fake_today: Optional[date] = None     # tests only

    # ---------- per-day limits (from the plan) ----------
    daily_ai_action_budget: int | None = None  # successful user-triggered actions in the web app
    max_schedules_per_day: int = 3        # AI-generated schedules; a user template costs nothing
    max_project_plans_per_day: int = 2
    max_project_plans_first_day: int = 5
    # Weekly-plan budget per day, per reason that triggered it.
    weekly_plan_caps: dict = field(default_factory=lambda: {
        "auto": 1, "reschedule": 2, "urgent_project": 1, "end_of_day_diff": 1})
    max_failed_attempts_per_kind: int = 3 # stops a broken action from burning the free quota

    # ---------- action loop limits ----------
    max_llm_calls_per_action: int = 4
    max_tool_calls_per_action: int = 4
    max_same_tool_in_row: int = 2

    # ---------- misc behaviour ----------
    plan_horizon_weeks: int = 4           # weekly plan covers this many weeks (this one + 3)
    plans_kept_before: int = 2            # previous weeks kept for retrieval
    max_references: int = 3               # the plan's Note says 3 (retrieval section says 5; Note wins)
    urgent_days: int = 1                  # deadline within N days of arrival = urgent
    plan_delete_grace_days: int = 14      # plan deletable only 14 days after deadline, with consent
    synthesis_weekday: int = 6            # Sunday
    synthesis_max_llm_calls_today: int = 40  # "hasn't used the limit for the day"
    episodic_prompt_chars: int = 50_000   # truncate huge prompts in the episodic log


CFG = Config()
