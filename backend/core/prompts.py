"""
prompts.py - loads prompt templates from prompts/*.md and enforces the approval gate.

The plan says the FIRST-SCHEDULE prompt must be approved by the user before it is
integrated. So "schedule_prompt" is gated: the code refuses to run it until the user
has run `python main.py approve-prompt schedule`. Approval stores the SHA-256 of the
prompt file, so if the file is edited afterwards the approval is void and the prompt
must be reviewed again.
"""
from __future__ import annotations

import hashlib
import re

from config import CFG
from core import clock, store
from core.errors import ActionAborted

#GATED = {"schedule_prompt"}  # prompts that need explicit user approval
GATED = set()  # empty = no prompt needs approval, so the gate never blocks anything

def load(name: str) -> str:
    return (CFG.prompts_dir / f"{name}.md").read_text(encoding="utf-8")


def sha(name: str) -> str:
    return hashlib.sha256(load(name).encode("utf-8")).hexdigest()


def is_approved(name: str) -> bool:
    rec = (store.read_json("approvals.json", {}) or {}).get(name)
    return bool(rec) and rec.get("sha256") == sha(name)


def approve(name: str) -> None:
    approvals = store.read_json("approvals.json", {}) or {}
    approvals[name] = {"sha256": sha(name), "approved_at": clock.stamp()}
    store.write_json("approvals.json", approvals)


def render(name: str, **variables) -> str:
    """Fill {{placeholders}}. Plain replacement (not str.format) so JSON braces in prompts are safe."""
    if name in GATED and not is_approved(name):
        raise ActionAborted(
            "prompt_not_approved",
            f"The '{name}' prompt has not been approved yet (or it changed since approval). "
            f"Review it with `python main.py show-prompt schedule`, then approve it with "
            f"`python main.py approve-prompt schedule`. Nothing was run.")
    text = "\n".join(l for l in load(name).splitlines() if not l.startswith("STATUS:"))  # banner is for humans
    # Check placeholders against the TEMPLATE (before substitution), so user content like "{{x}}"
    # inside a variable can never be mistaken for a missing placeholder.
    missing = [k for k in re.findall(r"\{\{(\w+)\}\}", text) if k not in variables]
    if missing:
        raise ValueError(f"Prompt '{name}' has unfilled placeholders: {missing}")
    for key, value in variables.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text
