# Debug shortcuts

> **What this file is for**: Fast paths for diagnosing failures in this module.
>
> **When to add an entry here**: When a session debugged a failure and found a useful diagnostic command, a log location that was non-obvious, or an error message whose real meaning differs from its text.
>
> Append entries newest-first. Each entry should include a date header,
> the symptom or pattern, the fix or approach, and (when possible) a
> reference to the audit log that led to the finding.
>
> This file is seeded empty. Claude sessions working in this module should
> append here when they learn something reusable (see `.context/PROTOCOL.md`).

<!-- Append entries below this marker. Do not delete the marker. -->
<!-- APPEND_ENTRIES_BELOW -->


## 2026-12-02 — First checks when the Desk looks wrong

| Symptom | Look at |
|---|---|
| The page says its tables are not there | `alembic current` on the server should say `009`; the deploy's migrate step did not run |
| A manager never answers | `SELECT status, error_message FROM jobs WHERE kind='pm' ORDER BY created_at DESC LIMIT 5;` — then `DESK_ENABLED`, the quota pause (`GET /api/quota`), and whether the manager row is `active` (`SELECT desk_id, name, status, failed_streak FROM desk_managers`) |
| "X did not answer after 3 tries" in a chat | three `pm` jobs for that desk failed or were lost; open them from the project's activity feed |
| A board is stale | `SELECT desk_id, last_intake_at, last_standup_at FROM desk_managers`; a standup needs new commits or jobs since the last look, 20 hours, and the guards (`desk_events` rows `pm_wake_system`; the runner log line `desk tick: {... 'held': ...}`) |
| No commits in a project's activity | `SELECT data FROM desk_events WHERE event='collector_problem' ORDER BY created_at DESC LIMIT 5;` — the repo path was unreadable or the fetch failed |
| Everything a manager did | `SELECT created_at, actor, event, data FROM desk_events WHERE desk_id='<id>' ORDER BY created_at DESC LIMIT 40;` |
| Runner log | `grep -i "desk" volumes/logs/runner.log | tail` — `desk loop started`, `desk tick: …`, `desk tick failed (non-fatal)` |
