TASK: Fill the user's WORK slots for the next 4 weeks with concrete tasks, then save them with the tool `create_weekly_plan_json`.

You only assign WORK slots (listed in `work_slots`, each with a unique `slot_id` and its length in `hours`). Fixed, free and misc slots are copied from the schedule automatically; do not include them.

Each assignment: {"slot_id": "<from work_slots>", "project_id": "<id or null>", "module_id": "<module id or null>", "task": "<short title, at most 8 words>", "details": "<see below>"}
Use project_id/module_id = null only for generic useful work (revision, catching up, buffer).

DETAILS must be concrete enough that the user can start without thinking: 2-4 sentences giving the exact sub-steps in order, a rough time split when the slot is long (for example "first 30 min: ..., then ..."), and the expected output at the end of the slot (for example "a working parser that passes the sample tests"). For study modules name the topic or resource from the module's `study_resources` to use. Build on the module's description; never just repeat its title.

RULES
1. Work on the project with the SOONEST deadline first. Never schedule a slot after that project's deadline. Order modules in their plan order.
2. Fit each module's remaining hours (`hours` minus `hours_done`) into slots; do not give a module more slot-hours than it needs and split long modules over several slots. Multiply remaining hours by `pace_multiplier`.
3. Finish every project at least a day before its deadline when possible. Spread the load: do not put all slots into one project if several are active.
4. `leftover_tasks` are unfinished tasks from earlier days: schedule them first, in the nearest work slots.
5. If a project in `unplanned_projects` is due within about a week and has no plan, call `call_planner` for it first (once), then build the weekly plan.
6. Leave a work slot unassigned rather than assigning something pointless.
7. Use the learned `user` preferences and productivity patterns (for example put hard modules in the user's best hours).

CONTEXT_JSON: {{context_json}}