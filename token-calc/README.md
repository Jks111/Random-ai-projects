# TokenCalc for Windows

Run `.\build.ps1` in the `token-calc` directory, then open `dist\TokenCalc.exe`. It runs locally and reads saved Codex activity. No API credentials, sign-in or running Python installation are needed for the packaged app.

## Find a task

1. Open **Tasks**. The first run imports recent files first. Wait until the header says **Checked** for a complete pass.
2. **Project** shows the local Codex project name or its folder name. **Task / chat** pairs the task number with the saved chat title, falling back to the date and time if the title is missing. Search by chat, project, model or short task ID. Select **Show prompt previews** to also search and display the first 120 characters of each task's first recorded user message.
3. Choose a row. **Full task tokens** includes recorded work across dates and filters. **Models and roles** distinguishes main responses, subagents, linked work and automatic reviews. **Responses** shows each recorded call. Reopen details to refresh the snapshot while a task is running.
4. Switch to **All history** to compare earlier tasks. A repeated request in a new Codex root turn gets a separate row even if the wording is identical. Clarifications and steering messages within the same root turn remain part of that task. Task numbers are local to a thread and can change on backfill. The short key is stable.
5. The chart and list respect the selected time, model, project and search filters. Selecting a bar narrows the figures. **Clear selection** restores the whole interval. Use **Export** for the filtered responses or **Export task** for the entire selected task. Files contain numeric metadata and short hashed references, without excerpts or folder names.

The current task first appears when Codex writes a response record. A call can include reused context, tool inputs and reasoning. The count can greatly exceed the text visible in a conversation.

## Identify your accounts

Open **Accounts** with **All accounts** selected to compare token totals and separate five-hour and weekly readings. Select **Name accounts** to set a local nickname for each account. Use the latest chat and last activity time to recognize each one. The account numbers stay stable in this database. They reflect discovery order and do not indicate which login is currently active. Selecting an account in the filter narrows the dashboard and shows its reset times.

The local session header identifies the account that created the chat. TokenCalc hashes that identifier, looks up the creator separately for linked threads and places older records without an ID under **Unknown**. **Mixed** indicates multiple known accounts and **Partly unknown** indicates some missing attribution. Open a task to see its complete breakdown across all filters. A task's percentage changes use the main thread's readings. When filtering for a different linked account, the changes are left blank.

If you switched accounts in an existing chat, the creator may differ from the account that actually paid for the work. To correct it, open the task, select the account and click **Set task account**. This changes attribution for the entire task, including its linked work and meter readings. Select **Automatic · chat creator** and click **Set task account** again to restore the original split. TokenCalc cannot infer a switch partway through one task. It does not read sign-in tokens, change accounts or verify billing.

Nicknames and task corrections are stored in the local database. Exports include a short hashed account reference and attribution source. Nicknames and raw account identifiers are omitted.

## Five-hour and weekly meters

**5h used** and **Weekly used** show the latest saved Codex account readings for the 300-minute and 10,080-minute windows. Each shows its own local reset date and time. Hover to check when it was sampled. An expired reading or missing reset time produces a dash on the dashboard. Both meters remain account-wide when you filter the token totals. Weekly usage follows Codex's reset schedule, irrespective of the selected date range.

The **5h tokens** column in **Accounts** counts local responses for each account from five hours before its recorded reset time through the present. It ignores dashboard filters. Hover over the count to see the window boundaries. An expired or missing window shows a dash. The [OpenAI Plus usage guide](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) explains why model settings, tools and context affect allowance usage. A fixed token cap cannot be inferred from these counts.

Each task shows the observed change as a share of the full allowance above the start and end readings. For example, **+13%** means the meter rose from 26% to 39%. The baseline is the previous main-thread reading if it was taken within five minutes before the task started in the same window. Otherwise, the first available reading during the task is used. If a window resets, usage falls, or there is insufficient data, that change shows a dash. The other window is evaluated independently. A zero means no visible change at the precision Codex reported.

These are observed account changes during a task. Concurrent work, gaps between readings, rounding and reporting delays can affect the result. TokenCalc never converts token counts into percentages. Older installations automatically rescan available logs once to import weekly readings.

## Counting rules

- Every valid `token_usage_record` contributes its reported `usage.total_tokens` once per response ID. The app rejects invalid counts, excludes unowned copies, and compares totals to independent snapshots. Cached input is already included in input. Reasoning is already included in output. Never sum them again.
- The task key comes from `root_turn_id`, with the turn ID as a fallback. The list shows the main model for the selected responses, or the available linked model when only linked work is selected. Multiple primary models appear with a plus count. The inspector distinguishes the reported model from a fallback taken from that turn's settings. Unknown fields show a dash or Unknown.
- **Coverage** identifies discrepancies, incomplete records and files without usable response records. Totals can differ from final thread counters. The app never fabricates extra responses to balance those counters. Older snapshot-only files are excluded. This measures locally recorded tokens, not a subscription balance or an invoice.
- Timestamps use the PC's current time zone. The dashboard groups by response time. A task crossing midnight can have a smaller figure in Today than in its full task view.

## Local history and privacy

TokenCalc searches `%CODEX_HOME%\sessions` or `%USERPROFILE%\.codex\sessions` and the sibling `archived_sessions` folder if present. It streams plain JSONL and Zstandard logs without modifying them. It checks every two seconds while running. Close to quit or choose **Settings → Hide in system tray** to continue monitoring. Pausing and reopening catch up on data still available on disk.

SQLite history lives at `%LOCALAPPDATA%\TokenCalc\usage.sqlite`. It contains timestamps, counts, model settings and hashed references. It is not encrypted. TokenCalc reads chat titles from `session_index.jsonl`, project names and assignments from `.codex-global-state.json`, and folder names from the session metadata. These labels and optional prompt excerpts stay in memory and are omitted from exports. Names are visible by default when sharing your screen. Files missing from the source do not purge indexed history. To reset, exit TokenCalc and move the TokenCalc data directory to a private backup location. Starting again creates a fresh index from available Codex files.

## Build and test

Use Windows with Python 3.14. Run `.\build.ps1` from PowerShell. It creates a project virtual environment, installs the pinned build dependencies, runs the test suite, creates the icon and packages `dist\TokenCalc.exe` with PyInstaller. The binary is unsigned. The first launch may take several seconds to unpack.

For development, run `.\.venv\Scripts\python.exe TokenCalc.py` or `.\.venv\Scripts\python.exe -m unittest -v`. Tests use synthetic temporary session files. The `--verify` option performs one background import into the normal database and exits. Set `LOCALAPPDATA` and `CODEX_HOME` in the test process to use isolated folders.

This first version has no automatic startup, custom retention rules, budgets, pricing, account integration or reconstructed totals from old snapshots. The [research probe](research/inspect_rollouts.py) is independent of the desktop app.
