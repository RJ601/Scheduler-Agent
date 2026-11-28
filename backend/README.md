# Personal Scheduler + Planner Agent

Scheduler agent (weekly schedule -> 4-week plan -> daily todo) and planner agent (project -> modules),
custom controller, Gemini (AI Studio free tier) with model fallbacks.

## Windows installer

Run `PauseSetup.exe` on 64-bit Windows, then open **Pause** from the Start
menu or desktop shortcut. Pause opens in an address-bar-free window using
Microsoft Edge, which must be installed. The tray icon opens Pause, opens the
local settings folder, or stops the app. The installed copy listens only at http://127.0.0.1:17865. It stores
SQLite, account files and credentials in `%LOCALAPPDATA%\Pause`.

Manual viewing and editing works offline. The installer includes synthetic
examples. For AI actions, put your own key after `GEMINI_API_KEY=` in the
`.env` in that settings folder. For Google Classroom, save your Google
Desktop OAuth client file there as `credentials.json`, then click **Sync
Google Classroom**. After you enable AI planning, keep Pause running for end-of-day replanning
and weekly learning. The app saves work locally when Gemini is unreachable and
checks again on its next maintenance pass or when restarted.

To build the installer on a Windows x64 development machine, first build
the frontend and install the backend's Node.js and Python dependencies.
From the repository root, run `python installer/build.py PauseSetup.exe`.

## Run the web app locally on Windows

In one VS Code PowerShell terminal opened at the repository root, install the
dependencies and build the frontend:

```powershell
cd frontend
npm install
npm run build
cd ..
cd backend
python -m pip install -r requirements.txt
npm install
npm start
```

Open http://localhost:5001. Express serves the built React app from
`frontend/dist` and the API on the same port. On subsequent runs, use
`npm start` from `backend`. After frontend changes, rerun `npm run build` from
`frontend` and refresh the page. For frontend development with hot reload, run
`npm run dev` from `frontend` in a second terminal and open http://localhost:5173.

The web app uses the existing Gemini settings in `backend/.env`. For offline
testing, run `$env:PAUSE_MOCK = "1"` before `npm start`. Set `PAUSE_PYTHON` if
the backend should use a specific Python executable.

The web app keeps each account's plans and settings in `data/accounts/<account-id>/`.
The schedule and each weekly plan include the original, AI revisions, and manual edits
in their JSON history. The bundled schedule, weekly plan, and to-do examples are
used before a user generates their own.

Use **Sync Google Classroom** from Deadlines to import assignments from the
connected Google account. For the first sync, put the Google Desktop OAuth client
file at `backend/credentials.json` and finish the Google sign-in in the browser
opened on the machine running the backend. Each app account gets its own Google
connection. Syncing imports deadlines and materials. **Start with AI** generates
modules only for the selected project. Classroom sync uses no Gemini calls.
The web and installed app share a per-account allowance of six Gemini requests
each calendar day in Karachi time, including retries and automatic planning.
After the two-week retention period, you can consent to delete a project.
Gemini can retain up to five project summaries for weekly work-style learning.

Keep the backend running for automatic refresh. The configured daily cutoff uses
Karachi time. At the cutoff after Sunday, the backend analyzes the closed week,
saves what it learns, and generates the next weekly plan with outstanding work.
It checks for missed rollover work when restarted. Automatic to-do generation
starts after you first select **Create to-do from weekly plan**.

## Python CLI setup
```
pip install -r requirements.txt
cp .env.example .env            # add GEMINI_API_KEY
# put your Google credentials.json in this folder (first Classroom run opens a browser login)
```
Offline demo without Gemini: add `--mock` before any command.

### Mock run (offline, no quota used)
```bash
python main.py --mock signup 
python main.py --mock start
```
To clean mock outputs before your real run:
- Delete the generated folders inside `data/`: `schedule`, `weekly_plans`, `todos`, `projects`, `episodic`, `limits`.

## First run (with Gemini)
```bash
python main.py signup                    # hobbies, routines, courses, constraints
python main.py start                     # schedule -> project plans -> weekly plan -> today's todo
```
Editing `prompts/schedule_prompt.md` after approval voids the approval (checked by hash).
Bringing your own schedule instead: `python main.py import-template my_schedule.json` (or the .xlsx format we produce); it costs no AI generation.

## Daily use
| Command | What it does |
|---|---|
| `poll-classroom` / `simulate-announcement --title .. --deadline YYYY-MM-DD` | imports Classroom deadlines and materials, or simulates an announcement |
| `start` | daily cycle: plans pending projects, weekly plan if needed, todo |
| `plan <id>` / `plan <id> --manual modules.json` | project plan by AI or by hand |
| `reschedule --feedback ".."`, `sync-schedule` | AI reschedule / pick up edits made in the Excel workbook (can run without feedback though)|
| `edit-plan <slot_id> --task ..`, `replan` | manual plan edit / rebuild today's todo |
| `todo add/edit/delete/done/undone` | edit today's todo |
| `reminder add/list/done/delete` | add/list/complete reminders for demos, meetings, seminars |
| `end-of-day` | archives original vs modified todo, logs time, reschedules leftovers, weekly synthesis when due |
| `show schedule/plan/weeks/projects/plans/references/traits/todo/episodic/limits` | retrieval |
| `show task T1`, `show slot 2026-11-09@15:00`, `show deadline <project_id>` | the "click" details |

## Where things are

```
scheduler_agent/
├── main.py              # command-line entry point (every command you run)
├── orchestrator.py      # App class: triggers, daily limits, end-of-day, weekly synthesis
├── retrieval.py         # read-only getters (schedule, plans, todo, projects, traits, ...)
├── config.py            # all limits, model names, timezone, paths
├── requirements.txt
├── .env.example         # copy to .env and add GEMINI_API_KEY
├── credentials.json     # YOUR Google OAuth file (you add this)
├── token.json           # created automatically after the first Google login
│
├── core/                # the engine
│   ├── controller.py    # runs one action: loop limits, tool validation, close check, staging commit
│   ├── llm_client.py    # Gemini calls, retries, model fallbacks, MockLLM (--mock)
│   ├── tools.py         # the tools the LLM may call
│   ├── schedule_io.py   # schedule validation, Excel workbook, weekly plan building
│   ├── memory.py        # working memory + per-day episodic memory
│   ├── limits.py        # per-day limits
│   ├── store.py         # JSON file store + staging area
│   ├── prompts.py       # loads prompts, schedule-prompt approval gate
│   ├── validation.py    # validators for LLM replies and tool arguments
│   ├── attachments.py   # reads text from pdf/docx/code attachments
│   ├── reminders.py     # simple reminders for demos, meetings, seminars
│   ├── clock.py, errors.py
│
├── agents/
│   ├── scheduler_agent.py   # schedule / weekly plan / todo / synthesis actions
│   ├── planner_agent.py     # project -> modules action
│   └── common.py
│
├── integrations/
│   └── classroom.py     # Google Classroom + Drive (scopes are set here)
│
├── prompts/             # all LLM prompts (edit these to change AI behaviour)
│   ├── agent_protocol.md, schedule_prompt.md, plan_project_prompt.md,
│   └── weekly_plan_prompt.md, todo_prompt.md, synthesis_prompt.md
│
├── tests/test_core.py   # offline tests
│
└── data/                # created on first run; ALL your stored data
    ├── approvals.json, state.json, traits.json, llm_status.json
    ├── schedule/        # current.json, current.xlsx (editable), history/, templates/
    ├── weekly_plans/    # one JSON per week (<monday date>.json)
    ├── projects/        # projects.json, plans/, references.json, progress.json, time_log.json
    ├── todos/           # <date>.json, archive/ (original vs modified, per day)
    ├── episodic/        # <date>.json: everything that happened that day
    ├── limits/          # <date>.json: daily limit counters
    ├── attachments/     # copies of project attachments
    └── downloads/       # files downloaded from Classroom/Drive
```

Always use the same `--data-dir` for every command (or none), because approvals, profile and plans are stored per data folder.

## How it is built
- `core/controller.py` runs one action: max 4 LLM + 4 tool calls, same tool max twice in a row, tool validation
  (exists / allowed / arguments / precondition / stale-environment check), LLM may `close` but the code verifies,
  incomplete work is discarded (tools write to a staging folder that is committed only after a verified close).
- `core/llm_client.py`: retry transient errors, fall back on quota/permanent errors, re-ask on invalid JSON, and when
  every model is exhausted tell the user when each limit resets.
- `core/memory.py`: working memory per action, evicted to `data/episodic/<day>.json` (prompts, replies, tool calls,
  results, failures, user edits).
- The LLM only fills *work* slots; fixed/free slots are copied by code, so dates, overlaps and deadlines are validated in code.
- `core/limits.py`: 3 schedules/day, 2 project plans/day (5 on day one), weekly-plan caps per reason (config.py).

## Python CLI planning defaults (adjustable in `config.py`)
- References: the Note says max **3**, the retrieval list says 5. I used 3.
- User template costs no generation, so AI generations are always max 3 per day (1+2, or 3 after a template).
- After a weekly plan exists today, a manual schedule/project-plan edit pauses weekly planning until tomorrow (stale flag rebuilds it then). An AI reschedule is also blocked while paused.
- A project that arrives today waits until tomorrow unless due today (first day plans everything, up to 5).
- "Weekly learning" runs at end of day on Sundays (or if overdue) when fewer than 40 LLM calls were used that day.
- Manual project plans and todo edits do not use AI quota.
- Classroom announcements are treated as work only if they contain words like assignment/project/due.

## Note
Incase you change data access for classroom, delete token.json, and change scopes accordingly in integrations/classroom.py, then run python main.py poll-classroom
