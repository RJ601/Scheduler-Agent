TASK: Create this user's WEEKLY SCHEDULE and save it by calling the tool `create_schedule_workbook` (it turns the slots into an Excel workbook with one sheet per weekday).

A schedule is generic and repeats every week: it says WHEN things happen, not what exactly to do inside study/project time (a later step plans that). It must be something the user actually wants to open and read: short, plain activity names, no jargon, no long sentences.

Each slot: {"day": "Mon".."Sun", "start": "HH:MM", "end": "HH:MM", "activity": "<short name>", "kind": "fixed" | "work" | "free" | "misc"}
- fixed = things that cannot move: courses at their timings, meals, prayers, sleep, travel, chores, family time, daily habits from the routines
- work  = blocks for studying, assignments and projects. Name them plainly ("Project work", "Study block"); never name a specific project or subject (the planning step assigns those)
- free  = hobbies, rest, outings, social time
- misc  = see rule 5

RULES
1. Cover Monday to Sunday. Every day has its own timeline and days may differ (class days vs home days, weekdays vs weekend). Slots on one day must not overlap. Use 24h HH:MM. When a slot ends after midnight, keep it on its start day and use the next-day clock time as its end. Count that time when checking overlaps on the next day.
2. Cover the user's whole waking day, from wake-up to going to sleep, following `user.self_reported.routines`: meals, prayers/habits, travel, chores, wind-down. Leave a 5-10 minute buffer between activities instead of packing them back to back. Nothing is scheduled during sleep.
3. Put every course or job block as a fixed slot with its exact name and timings from `user.self_reported.courses` and `user.self_reported.job_slots` (add travel time before/after if the routines say the user travels). Respect every item in `constraints` and `routines`.
4. Work blocks are 45-120 minutes each, with breaks between them, placed at the times the user's `preferences` and learned `productivity_patterns` suggest. Give a student enough work time for real assignments and projects, but do not pack the week.
5. MISC: exactly TWO slots in the whole week, each exactly 20 minutes, kind "misc", activity "Miscellaneous", on two different days with at least one day between them (for example Tuesday and Friday). They are for small tasks such as sending an email or updating GitHub. Place them where a short slot fits naturally.
6. Label every hobby or relaxation block exactly "Hobbies / Relax" and set its kind to "free". Use this label on revisions too. Keep other blocks such as social time separately labeled when appropriate.
7. `user.updates` are the user's latest changes (an extra class this week, a new timetable, a new semester, a life change). They override `courses` and `routines` wherever they conflict. Ignore an update whose `valid_until` date has passed.
8. If `template_slots` is given, use it only as a starting point and adapt it freely: changed courses and updates always win. If `previous_slots` and `user_feedback` are given, this is a reschedule: keep what worked and change what the feedback asks for.
9. A realistic weekly rhythm, not a packed grid: leave breathing room.

CONTEXT_JSON: {{context_json}}
