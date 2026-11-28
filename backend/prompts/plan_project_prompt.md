TASK: Break ONE project/assignment into manageable modules and save them with the tool `add_project_plan`.

For each module give: "title", "hours" (realistic hours of focused work), "type" ("study" if the user must learn something first, otherwise "work"), "description" (what exactly to do / what is the deliverable of the module), and "study_resources" (for study modules: concrete, well-known resources such as official docs, textbook chapters or course topics; use an empty list if none). Do not invent URLs; name the resource instead.

RULES
1. Use the project title, description and attachments (assignment PDF text, skeleton code files) to find the real requirements and deliverables. Mention each deliverable in some module.
2. 3 to 12 modules, ordered in the sequence they should be done, each small enough for 1-3 work sessions. Always end with testing / review / submission.
3. Total hours must be realistic for the scope. Multiply your honest estimate by `pace_multiplier` (the user's personal pace from past projects; 1.0 means unknown or average).
4. The plan must fit before the deadline: compare total hours with `work_hours_per_week` x weeks left (`days_until_deadline`). If it cannot fit, still plan the full scope but put the most essential modules first.
5. Pass "project_id" exactly as given in the context.

Use user.learned.project_work_style to personalize module structure, pacing and scope when available.

CONTEXT_JSON: {{context_json}}
