"""
store.py - tiny JSON file store plus the Staging area.

Everything persistent is a JSON (or xlsx) file under CFG.data_dir.  Paths are
passed around as relative strings with "/" separators, e.g. "schedule/current.json".

Staging is how "never save changes of an incomplete task" is enforced: while an
action runs, tools write ONLY into data/.staging/<action_id>/.  The controller
copies staged files into the real data folder only after the LLM closes the
action AND the code verifies the work is really done.  Otherwise the staging
folder is deleted and the live data is untouched.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from config import CFG
from core import clock


def data_path(rel: str) -> Path:
    return CFG.data_dir.joinpath(*rel.split("/"))


def exists(rel: str) -> bool:
    return data_path(rel).exists()


def read_json(rel: str, default=None):
    p = data_path(rel)
    if not p.exists():
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _atomic_write(p: Path, obj) -> None:
    """Write to a temp file then rename, so a crash never leaves half a JSON file."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False, default=str)
    os.replace(tmp, p)


def write_json(rel: str, obj) -> None:
    _atomic_write(data_path(rel), obj)


def list_files(rel_dir: str, suffix: str = ".json") -> list[str]:
    """Sorted file names (not paths) inside a data sub-folder."""
    d = data_path(rel_dir)
    return sorted(p.name for p in d.glob(f"*{suffix}")) if d.exists() else []


def fingerprint(rels: list[str]) -> str:
    """
    Hash of the CONTENT of the given files/folders. The controller takes one when
    an action starts and re-checks it before every tool call: if it changed, the
    LLM is working from a stale picture of the world (stale precondition).
    """
    h = hashlib.sha1()
    for rel in rels:
        p = data_path(rel)
        if not p.exists():
            h.update(f"missing:{rel}".encode())
            continue
        files = sorted(p.rglob("*")) if p.is_dir() else [p]
        for f in files:
            if f.is_file():
                h.update(str(f.relative_to(CFG.data_dir)).encode())
                h.update(f.read_bytes())
    return h.hexdigest()


class Staging:
    """Scratch folder for one action. See module docstring."""

    def __init__(self, action_id: str):
        self.root = CFG.data_dir / ".staging" / action_id

    def path(self, rel: str) -> Path:
        """Absolute path inside staging (parent folders are created)."""
        p = self.root.joinpath(*rel.split("/"))
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def has(self, rel: str) -> bool:
        return self.root.joinpath(*rel.split("/")).exists()

    def write_json(self, rel: str, obj) -> None:
        _atomic_write(self.path(rel), obj)

    def read_json(self, rel: str, default=None):
        p = self.root.joinpath(*rel.split("/"))
        if not p.exists():
            return default
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    def files(self) -> list[str]:
        if not self.root.exists():
            return []
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file())

    def commit(self) -> None:
        """Move every staged file into the live data folder, then delete staging."""
        for rel in self.files():
            dest = data_path(rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(self.root.joinpath(*rel.split("/")), dest)
        self.discard()

    def discard(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

def versioned(old, new, source, **metadata):
    history = list((old or {}).get("history", []))
    if old and not history:
        history.append({k: v for k, v in old.items() if k != "history"})
    entry = {**new, **metadata, "source": source, "saved_at": clock.stamp()}
    return {**entry, "history": [*history, entry]}
