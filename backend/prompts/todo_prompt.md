TASK: Create TODAY's todo list from today's planned work slots and save it with the tool `create_todo`.

Each item: {"details": "<concrete task>", "priority": "high" | "medium" | "low", "time_slot": "HH:MM-HH:MM", "plan_slot_id": "<slot_id from today_slots or null>"}

RULES
1. Create one item per entry in `today_slots`, keeping its time slot and slot_id. `details` must say what exactly to do and the expected output of the slot, built from that slot's `task` and `details` (you may turn them into a short ordered list of steps). For a project slot (project_id set), use exactly one item with that slot_id and its task title. The app supplies project and module details separately.
2. Do NOT create items for `misc_slots_today`: the system adds those itself (a 20-minute slot for small tasks such as emails or GitHub updates).
3. Items in `leftover_tasks` are carry-overs: include them inside today's work slots with priority "high", never overlapping another item.
4. `already_completed` are done: do NOT recreate them. Only plan what remains.
5. Priority: the soonest deadline and the hardest module get "high"; light revision gets "low".
6. Keep work outside the times in `fixed_today`. In the desktop app, Pause copies these activities, including routines and hobbies, directly from the weekly plan.

CONTEXT_JSON: {{context_json}}
