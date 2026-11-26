TASK: Learn about this user from the last week and save it with the tool `update_user_traits`.

`week_summary` compares what the system GENERATED (schedules, plans, todo lists) with what the USER changed (added, deleted, modified, completed tasks, manual schedule/plan edits). From the differences infer the user's preferences, productivity patterns and traits. Merge with `user.learned` (previous findings): keep what is still true, update or drop what the new week contradicts.

Return three lists of SHORT, specific, evidence-based statements (at most 8 each):
- preferences: how the user likes their schedule/plan (e.g. "moves heavy tasks to after 20:00")
- productivity_patterns: when/how they get work done (e.g. "completes ~80% of evening tasks, ~40% of morning ones")
- traits: stable tendencies (e.g. "underestimates coding modules by ~30%")
Do not state anything the data does not support; with too little data, keep lists short.

OPTIONAL: if a finished project in `reference_candidates` would help estimate the user's pace on future projects, call `save_project_reference` for at most one of them (only 3 references can exist; see `stored_references`).

CONTEXT_JSON: {{context_json}}
