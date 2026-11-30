# Gotchas

> **What this file is for**: Non-obvious traps, unexpected behaviors, and things that look like they should work but don't.
>
> **When to add an entry here**: When a session hit a trap — something implicit, an ordering requirement, a race condition, an environment-specific behavior — that a future session should know about before making similar changes.
>
> Append entries newest-first. Each entry should include a date header,
> the symptom or pattern, the fix or approach, and (when possible) a
> reference to the audit log that led to the finding.
>
> This file is seeded empty. Claude sessions working in this module should
> append here when they learn something reusable (see `.context/PROTOCOL.md`).

<!-- Append entries below this marker. Do not delete the marker. -->
<!-- APPEND_ENTRIES_BELOW -->

## 2026-11-19 — Scheduled jobs use origin_channel="scheduler", which outbox.py silently drops

`src/notify/outbox.py:113` `should_notify_job()` requires `origin_channel ∈ (telegram, web, cli)`; scheduled jobs are enqueued with `origin_channel="scheduler"`, so `build_job_notice()` returns `None` and nothing is enqueued — this is intentional Phase-1 spec (see outbox.py:61–66). The practical consequence is that every scheduled job's completion summary is dropped: skills that document a "Telegram summary" step are no-ops for all twice-daily or cron-triggered runs. The only record of a scheduled run's output is `jobs.result['summary']` and `volumes/audit_log/<job_id>.jsonl`. To route scheduled completions to Telegram, add `"scheduler"` to `COMPLETION_DM_CHANNELS` or special-case the relevant skill in `build_job_notice`.

_Evidence: job `3a8a927e`_
