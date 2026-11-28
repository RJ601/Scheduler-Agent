"""
attachments.py - best-effort text extraction from project attachments (pdf, docx, code, folders).

Degrades gracefully: if pypdf / python-docx are not installed, or a file is binary,
that file is just skipped. Output is truncated so a big skeleton-code folder cannot
blow up the prompt.
"""
from __future__ import annotations

from pathlib import Path

TEXT_EXT = {".txt", ".md", ".py", ".c", ".cpp", ".h", ".hpp", ".java", ".js", ".ts", ".json", ".csv",
            ".sh", ".ipynb", ".sql", ".html", ".css", ".yaml", ".yml", ".tex", ".r", ".m"}


def _read_one(path: Path, limit: int) -> str:
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            from pypdf import PdfReader
            return "\n".join((pg.extract_text() or "") for pg in PdfReader(str(path)).pages)[:limit]
        if ext == ".docx":
            from docx import Document
            return "\n".join(p.text for p in Document(str(path)).paragraphs)[:limit]
        if ext in TEXT_EXT:
            return path.read_text(encoding="utf-8", errors="ignore")[:limit]
    except Exception:  # missing library or corrupt file: skip quietly
        return ""
    return ""


def extract_all(paths: list[str], per_file: int = 4000, total: int = 14000, max_files: int = 30) -> list[dict]:
    """Return [{"file": name, "text": ...}] for files and (recursively) folders, within the size budget."""
    files: list[Path] = []
    for raw in paths:
        p = Path(raw)
        files += sorted(f for f in p.rglob("*") if f.is_file()) if p.is_dir() else [p]
    out, used = [], 0
    for f in files[:max_files]:
        if used >= total:
            break
        text = _read_one(f, min(per_file, total - used))
        out.append({"file": f.name, "text": text} if text else {"file": f.name, "text": "(binary or unreadable, name only)"})
        used += len(text)
    return out
