"""
classroom.py - Google Classroom (+ Drive) input source.

fetch_new() returns NEW assignments/announcements as plain dicts:
    {"gcr_id", "title", "text", "deadline" (YYYY-MM-DD or None), "attachments": [local paths]}
Drive attachments (pdf, docs, and whole folders with skeleton code) are downloaded into
data/downloads/<id>/ so the planner can read them.

NOTE: written against the public Classroom/Drive v1 APIs but NOT exercised against your live
account while this project was built (no access to your credentials). If a field name differs,
this is the one file to adjust. Google libraries are imported lazily so the rest of the
project runs without them (e.g. in simulated mode).
"""
from __future__ import annotations

import io
import re
from pathlib import Path

from config import CFG

SCOPES = [
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.announcements.readonly",
    "https://www.googleapis.com/auth/classroom.coursework.me",
    "https://www.googleapis.com/auth/drive.readonly",
]
# Announcements are free text, so only treat them as projects when they look like work was assigned.
WORK_WORDS = re.compile(r"\b(assignment|project|homework|hw|deadline|due|submit|submission|lab|quiz)\b", re.I)
_FOLDER = "application/vnd.google-apps.folder"


def _services():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    creds = None
    if CFG.token_file.exists():
        creds = Credentials.from_authorized_user_file(str(CFG.token_file), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:  # first run: opens a browser for Google login using your credentials.json
            creds = InstalledAppFlow.from_client_secrets_file(str(CFG.credentials_file), SCOPES).run_local_server(port=0, authorization_prompt=None)
        CFG.token_file.write_text(creds.to_json())
    return build("classroom", "v1", credentials=creds), build("drive", "v3", credentials=creds)


def _pages(request_fn, key: str, **kw) -> list:
    """Follow nextPageToken until all pages are read."""
    out, token = [], None
    while True:
        resp = request_fn(pageToken=token, **kw).execute()
        out += resp.get(key, [])
        token = resp.get("nextPageToken")
        if not token:
            return out


def _download(drive, file_id: str, dest_dir: Path, depth: int = 0) -> list[str]:
    """Download one Drive file, or recurse into a folder (skeleton-code folders)."""
    from googleapiclient.http import MediaIoBaseDownload

    meta = drive.files().get(fileId=file_id, fields="id,name,mimeType").execute()
    dest_dir.mkdir(parents=True, exist_ok=True)
    if meta["mimeType"] == _FOLDER:
        if depth > 3:
            return []
        kids = _pages(drive.files().list, "files", q=f"'{file_id}' in parents and trashed=false", fields="nextPageToken, files(id)")
        paths = []
        for k in kids:
            paths += _download(drive, k["id"], dest_dir / meta["name"], depth + 1)
        return paths
    if meta["mimeType"].startswith("application/vnd.google-apps."):   # Google Docs/Slides/Sheets -> export as PDF
        req, name = drive.files().export_media(fileId=file_id, mimeType="application/pdf"), meta["name"] + ".pdf"
    else:
        req, name = drive.files().get_media(fileId=file_id), meta["name"]
    buf = io.BytesIO()
    dl = MediaIoBaseDownload(buf, req)
    done = False
    while not done:
        _, done = dl.next_chunk()
    path = dest_dir / name
    path.write_bytes(buf.getvalue())
    return [str(path)]


def _materials(drive, materials: list, dest: Path) -> list[str]:
    paths = []
    for m in materials or []:
        df = m.get("driveFile", {}).get("driveFile")
        if df:
            try:
                paths += _download(drive, df["id"], dest)
            except Exception:   # one bad attachment must not lose the whole assignment
                continue
    return paths


def fetch_new(seen_ids: set[str]) -> list[dict]:
    classroom, drive = _services()
    found = []
    for course in _pages(classroom.courses().list, "courses", courseStates=["ACTIVE"]):
        cid = course["id"]
        for w in _pages(classroom.courses().courseWork().list, "courseWork", courseId=cid):
            gid = f"cw:{cid}:{w['id']}"
            if gid in seen_ids:
                continue
            due = w.get("dueDate")
            deadline = f"{due['year']:04d}-{due['month']:02d}-{due['day']:02d}" if due else None
            found.append({"gcr_id": gid, "title": f"[{course.get('name', '')}] {w['title']}", "text": w.get("description", ""),
                          "deadline": deadline, "attachments": _materials(drive, w.get("materials"), CFG.data_dir / "downloads" / gid.replace(":", "_"))})
        for a in _pages(classroom.courses().announcements().list, "announcements", courseId=cid):
            gid = f"an:{cid}:{a['id']}"
            text = a.get("text", "")
            if gid in seen_ids or not WORK_WORDS.search(text):
                continue
            found.append({"gcr_id": gid, "title": f"[{course.get('name', '')}] {text[:60]}", "text": text, "deadline": None,
                          "attachments": _materials(drive, a.get("materials"), CFG.data_dir / "downloads" / gid.replace(":", "_"))})
    return found
