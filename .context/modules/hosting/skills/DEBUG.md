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

## 2026-12-01 — Host stoppages are diagnosable by cross-referencing credential_canary launchd log against notifications table

When the host process stops unexpectedly, check the `credential_canary` launchd service log alongside the `notifications` table to correlate timing. The canary log records credential-check heartbeats; a gap in those heartbeats pinpoints when the host went down. Cross-referencing with notification rows that were enqueued but never delivered confirms the outage window and distinguishes a clean shutdown from a crash.

_Evidence: job `8298eb1d`_

## 2026-07-10 — Python launchd services silently buffer stdout — set PYTHONUNBUFFERED

When a Python service runs under launchd, stdout is block-buffered by default, so log lines never appear in `volumes/logs/*.log` until the buffer fills or the process exits. This makes the service look silent or broken even when it is functioning. Fix by adding `PYTHONUNBUFFERED=1` (or `-u` flag) to the launchd plist `EnvironmentVariables` dict so output is line-buffered from startup. Confirm the fix by tailing the log immediately after a restart and verifying lines appear in real time.

_Evidence: job `87782ecf`_

## 2026-04-20 — Runner keeps restarting (launchd throttling)

Check `launchctl list | grep com.assistant` for non-zero exit status, then `tail -100 volumes/logs/runner.err.log`.

**Common causes** (check in order):
1. Postgres/Redis not running → `brew services start postgresql@15 redis`
2. Migration not applied → `pipenv run alembic upgrade head`
3. Python imports failing → `pipenv install`
4. `ANTHROPIC_API_KEY` set → remove from shell rc files
5. `claude` CLI missing → `curl -fsSL https://claude.ai/install.sh | bash`

If launchd backs off, uninstall+reinstall after fixing: `bash scripts/install-launchd.sh uninstall` then `bash scripts/install-launchd.sh`.

## 2026-04-20 — cloudflared has no active connections

```bash
cloudflared tunnel info ai-server
tail -20 /Library/Logs/com.cloudflare.cloudflared.err.log
```

**Checklist**: (1) Config at `/etc/cloudflared/`? (2) Credentials JSON there too? (3) Plist has `tunnel run` args? (4) Service started with `sudo launchctl bootstrap system`?
