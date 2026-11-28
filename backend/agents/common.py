"""common.py - small helpers shared by both agents' context builders."""
from __future__ import annotations

import retrieval


def pace_multiplier() -> float:
    """
    Personal pace from stored project references: average of (hours actually taken / hours planned).
    >1 means the user is slower than plans assume, <1 faster. Defaults to 1.0 with no references.
    """
    ratios = [r["actual_hours"] / r["planned_hours"] for r in retrieval.get_project_references() if r.get("planned_hours") and r.get("actual_hours") is not None]
    return round(sum(ratios) / len(ratios), 2) if ratios else 1.0

def traits_brief() -> dict:
    t = retrieval.get_user_traits()
    return {"self_reported": t.get("self_reported", {}),
            "updates": retrieval.active_updates(),   # e.g. "extra class this week", "semester changed"
            "learned": t.get("learned", {})}