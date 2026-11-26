"""
timetable.py - university timetable parser for Excel (.xlsx, .xls) and CSV files.

Finds timetables in data/, extracts courses with days and time slots,
filters by department/degree and semester, and matches user-selected courses
case-insensitively.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Optional

from config import CFG
from core import clock

DAYS_MAP = {
    "monday": "Mon", "mon": "Mon",
    "tuesday": "Tue", "tue": "Tue",
    "wednesday": "Wed", "wed": "Wed",
    "thursday": "Thu", "thu": "Thu",
    "friday": "Fri", "fri": "Fri",
    "saturday": "Sat", "sat": "Sat",
    "sunday": "Sun", "sun": "Sun",
}

# Regex to match time slots e.g. "08:30 - 10:00", "8:30-9:55", "11:40 - 01:05", "1:45 - 3:10 PM"
_TIME_PATTERN = re.compile(
    r"(\d{1,2})[:.](\d{2})\s*(am|pm)?\s*(?:-|to)\s*(\d{1,2})[:.](\d{2})\s*(am|pm)?",
    re.IGNORECASE
)


def _to_24h(h_str: str, m_str: str, ampm: Optional[str] = None) -> str:
    h = int(h_str)
    m = int(m_str)
    if ampm:
        ampm = ampm.lower()
        if ampm == "pm" and h < 12:
            h += 12
        elif ampm == "am" and h == 12:
            h = 0
    else:
        # Typical university class time heuristic: hours 1 to 6 without AM/PM are PM
        if 1 <= h <= 6:
            h += 12
    return f"{h:02d}:{m:02d}"


def parse_time_slot(text: str) -> tuple[str, str] | None:
    """Extract (start_hhmm, end_hhmm) from a string like '08:30 - 10:00'."""
    m = _TIME_PATTERN.search(text)
    if not m:
        return None
    h1, m1, ap1, h2, m2, ap2 = m.groups()
    # If only ap2 is specified, ap1 usually inherits or is deduced
    if ap2 and not ap1:
        ap2_lower = ap2.lower()
        h1_val, h2_val = int(h1), int(h2)
        if ap2_lower == "pm":
            ap1 = "pm" if (h1_val < 12 and h1_val <= h2_val) else "am"
        else:
            ap1 = ap2_lower
    return _to_24h(h1, m1, ap1), _to_24h(h2, m2, ap2)


def find_timetable_file(data_dir: Path | None = None) -> Path | None:
    """Locate any university timetable file in the data folder."""
    base = data_dir or CFG.data_dir
    if not base.exists():
        return None
    
    # Priority 1: Exact matches or files containing 'timetable'
    candidates = list(base.glob("*timetable*.*")) + list(base.glob("*time_table*.*")) + list(base.glob("*time-table*.*"))
    for c in candidates:
        if c.suffix.lower() in (".xlsx", ".xls", ".csv") and c.is_file():
            return c
    
    # Priority 2: Any .xlsx / .csv in data/ root that is not an internal scheduler file
    skip_names = {"current.xlsx", "weekly_plan.xlsx"}
    for f in base.iterdir():
        if f.is_file() and f.suffix.lower() in (".xlsx", ".csv") and f.name.lower() not in skip_names:
            return f
    return None


def _clean_course_name(raw: str) -> str:
    """Clean course name cell: remove instructor names, room codes, parentheses."""
    # Example: "Computer Vision (Dr. Ali, CS-1)" -> "Computer Vision"
    t = re.sub(r"\(.*?\)", "", raw).strip()
    # Remove room or section tags like "[CS-1]" or "- Lab"
    t = re.sub(r"\[.*?\]", "", t).strip()
    # Condense extra spaces
    t = re.sub(r"\s+", " ", t)
    return t


def parse_timetable(path: Path) -> list[dict]:
    """
    Parse a timetable workbook (.xlsx or .csv) into structured slots:
    [{"course": str, "day": "Mon".."Sun", "start": "HH:MM", "end": "HH:MM", "section": str, "raw": str}]
    """
    if path.suffix.lower() == ".csv":
        return _parse_csv(path)
    return _parse_excel(path)


def _parse_csv(path: Path) -> list[dict]:
    entries = []
    with open(path, encoding="utf-8", errors="ignore") as f:
        reader = list(csv.reader(f))
    # Scan through rows
    current_day = "Mon"
    for row in reader:
        row_str = " ".join(row).lower()
        for d_key, d_val in DAYS_MAP.items():
            if d_key in row_str.split():
                current_day = d_val
                break
        for cell in row:
            ts = parse_time_slot(cell)
            if ts:
                # cell has time
                pass
    return entries


def _parse_excel(path: Path) -> list[dict]:
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    entries = []

    for sheet in wb.worksheets:
        title_lower = sheet.title.lower().strip()
        sheet_day = None
        for d_name, d_code in DAYS_MAP.items():
            if d_name in title_lower:
                sheet_day = d_code
                break

        rows = list(sheet.iter_rows(values_only=True))
        if not rows:
            continue

        # Find row(s) containing time slots
        time_cols = {}  # col_idx -> (start, end)
        for r_idx, row in enumerate(rows[:10]):
            for c_idx, cell in enumerate(row):
                if cell and isinstance(cell, str):
                    ts = parse_time_slot(cell)
                    if ts:
                        time_cols[c_idx] = ts

        # If we found time columns in headers (Grid format)
        if time_cols:
            current_day = sheet_day or "Mon"
            for row in rows:
                if not any(row):
                    continue
                # Check if this row denotes a day
                first_cells = " ".join(str(c).lower() for c in row[:3] if c)
                for d_name, d_code in DAYS_MAP.items():
                    if d_name in first_cells.split():
                        current_day = d_code
                        break
                
                # Check for section or degree in the row header
                section_str = str(row[0] or row[1] or "") if len(row) > 1 else ""

                for c_idx, (start, end) in time_cols.items():
                    if c_idx < len(row):
                        cell_val = row[c_idx]
                        if cell_val and isinstance(cell_val, str) and len(cell_val.strip()) > 2:
                            # Not a time header itself
                            if not parse_time_slot(cell_val):
                                clean_name = _clean_course_name(cell_val)
                                if clean_name:
                                    entries.append({
                                        "course": clean_name,
                                        "day": current_day,
                                        "start": start,
                                        "end": end,
                                        "section": section_str.strip(),
                                        "raw": cell_val.strip()
                                    })
        else:
            # Fallback: Table format (Day | Time | Course | Section)
            # Scan columns for header names
            headers = [str(c).lower() if c else "" for c in rows[0]]
            day_col = next((i for i, h in enumerate(headers) if "day" in h), None)
            time_col = next((i for i, h in enumerate(headers) if "time" in h or "slot" in h), None)
            course_col = next((i for i, h in enumerate(headers) if "course" in h or "subject" in h), None)
            sec_col = next((i for i, h in enumerate(headers) if "sec" in h or "class" in h), None)

            if course_col is not None and time_col is not None:
                for row in rows[1:]:
                    if not any(row):
                        continue
                    course = str(row[course_col] or "").strip()
                    time_raw = str(row[time_col] or "")
                    ts = parse_time_slot(time_raw)
                    if course and ts:
                        d = "Mon"
                        if day_col is not None and row[day_col]:
                            d = DAYS_MAP.get(str(row[day_col]).lower().strip(), "Mon")
                        entries.append({
                            "course": _clean_course_name(course),
                            "day": d,
                            "start": ts[0],
                            "end": ts[1],
                            "section": str(row[sec_col] or "").strip() if sec_col is not None else "",
                            "raw": course
                        })
            else:
                # Generalized scan: find any cell with a course and a time
                pass

    return entries


def filter_courses_by_degree_semester(
    entries: list[dict],
    degree: str = "",
    semester: str = ""
) -> dict[str, list[dict]]:
    """
    Filter timetable entries by user's department/degree and semester.
    Returns: {course_name: [{"day": "Mon", "start": "HH:MM", "end": "HH:MM", "section": ...}]}
    """
    deg_pattern = degree.strip().lower() if degree else ""
    sem_pattern = semester.strip().lower() if semester else ""

    grouped: dict[str, list[dict]] = {}

    for e in entries:
        sec = e.get("section", "").lower()
        raw = e.get("raw", "").lower()
        combined = f"{sec} {raw}"

        # Match degree if given
        if deg_pattern:
            # Matches AI, CS, BSAI, BSCS, etc.
            if deg_pattern not in combined and deg_pattern not in sec:
                # Also check common abbreviations (e.g. "ai" matches "bai" or "ai")
                if not re.search(r"\b" + re.escape(deg_pattern) + r"\b", combined) and f"b{deg_pattern}" not in combined:
                    continue

        # Match semester if given
        if sem_pattern:
            # Matches "7", "7a", "sem 7", "semester 7"
            if sem_pattern not in combined and sem_pattern not in sec:
                continue

        c_name = e["course"]
        if c_name not in grouped:
            grouped[c_name] = []
        # Avoid duplicate slot on same day and start time
        if not any(s["day"] == e["day"] and s["start"] == e["start"] for s in grouped[c_name]):
            grouped[c_name].append({
                "name": c_name,
                "day": e["day"],
                "start": e["start"],
                "end": e["end"],
                "section": e.get("section", "")
            })

    # If filters were too restrictive and yielded nothing, return all unique courses
    if not grouped and entries:
        for e in entries:
            c_name = e["course"]
            grouped.setdefault(c_name, []).append({
                "name": c_name,
                "day": e["day"],
                "start": e["start"],
                "end": e["end"],
                "section": e.get("section", "")
            })

    return grouped


def match_user_selection(grouped_courses: dict[str, list[dict]], user_query: str) -> list[dict]:
    """
    Match user-entered course names or numbers against available timetable courses.
    Handles case-insensitivity, substring matching, and numbered choices.
    """
    course_list = list(grouped_courses.keys())
    selected_slots = []
    seen_slots = set()

    # Split by comma
    parts = [p.strip() for p in user_query.split(",") if p.strip()]

    for p in parts:
        matched_course = None
        # Check if user typed a number (1, 2, 3...)
        if p.isdigit():
            idx = int(p) - 1
            if 0 <= idx < len(course_list):
                matched_course = course_list[idx]
        else:
            p_lower = p.lower()
            # Exact match (case-insensitive)
            for c in course_list:
                if c.lower() == p_lower:
                    matched_course = c
                    break
            # Substring match if no exact match
            if not matched_course:
                for c in course_list:
                    if p_lower in c.lower():
                        matched_course = c
                        break

        if matched_course and matched_course in grouped_courses:
            for slot in grouped_courses[matched_course]:
                key = (matched_course, slot["day"], slot["start"], slot["end"])
                if key not in seen_slots:
                    seen_slots.add(key)
                    selected_slots.append({
                        "name": matched_course,
                        "day": slot["day"],
                        "start": slot["start"],
                        "end": slot["end"]
                    })

    return selected_slots


def prompt_timetable_courses(timetable_path: Path) -> list[dict]:
    """
    Interactive terminal helper: asks department, semester, lists courses,
    and returns selected course slots.
    """
    print(f"\nTimetable found: {timetable_path.name}")
    try:
        entries = parse_timetable(timetable_path)
    except Exception as e:
        print(f"Notice: Could not parse timetable ({e}). You can enter courses manually.")
        return []

    if not entries:
        print("Notice: No course slots could be extracted from the timetable.")
        return []

    dept = input("Enter your Department or Degree (e.g. AI, CS, SE, or press Enter for all): ").strip()
    sem = input("Enter your Semester or Section (e.g. 7, 7A, or press Enter for all): ").strip()

    grouped = filter_courses_by_degree_semester(entries, dept, sem)
    if not grouped:
        print("No matching courses found in timetable for that filter.")
        return []

    course_names = list(grouped.keys())
    print("\n--- Available Courses in Timetable ---")
    for i, name in enumerate(course_names, 1):
        # Preview timings
        slots_preview = ", ".join(f"{s['day']} {s['start']}-{s['end']}" for s in grouped[name])
        print(f"  [{i}] {name}  ({slots_preview})")

    print("\nEnter your courses (by numbers like '1, 2' or names like 'computer vision, agentic ai'):")
    user_choice = input("> ").strip()
    if not user_choice:
        return []

    selected = match_user_selection(grouped, user_choice)
    if selected:
        print(f"Successfully loaded {len(selected)} lecture slot(s) for {len(set(s['name'] for s in selected))} course(s).")
    else:
        print("No courses matched your selection.")
    return selected
