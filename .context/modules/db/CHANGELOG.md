# Changelog: db / models

<!-- Newest entries at top. Every session that modifies this module appends here. -->

## 2026-12-04 — Migration 010: two columns and three indexes for Desk work orders

**Agent task**: Project Desk phase 2, plan task 2.
**Files changed**: `alembic/versions/010_desk_orders.py` (new), `alembic/applied_history.txt` (`010`), `src/models.py`.
**Why**: `desk_work_orders.model` (the model a manager asked for), `desk_items.spend_ok_usd` (the worker spend the owner last approved), and indexes for the three questions the tick asks every minute (`job_id`, `eval_job_id`, `desk_id, status`).
**Side effects**: additive only; nothing existing changes and nothing is backfilled. Head is `010`.
**Gotchas discovered**: none.

## 2026-12-02 — `QUEUE_JOBS` comment: a third front-of-queue producer

- `src/db.py` — comment only. `src/desk/actions.enqueue_pm(front=True)` LPUSHes the `pm` job an owner message wakes, beside the two quota requeues and the deploy autopilot. No behaviour change in this module.

## 2026-12-02 — Migration 009: the Project Desk ledger (eight `desk_*` tables)

**Agent task**: Project Desk phase 1, Task 1 (plan-2026-12-02-project-desk-phase1).
**Files changed**:
- `alembic/versions/009_project_desk.py` — creates `desk_managers`, `desk_items`, `desk_work_orders`, `desk_deliveries`, `desk_messages`, `desk_lessons`, `desk_commits`, `desk_events` with their indexes. Additive only: no existing table is altered, no backfill.
- `src/models.py` — the eight ORM classes (`DeskManager` … `DeskEvent`), partial indexes declared with both `postgresql_where` and `sqlite_where`.
- `alembic/applied_history.txt` — `009` appended.
- `tests/test_migrations.py`, `tests/test_desk_models.py` — head is 009; 009 round-trips on SQLite; ORM columns equal the migration's; `test_startup_check_exits_on_a_gap…` now pins `settings.server_root` to the checkout (it read the production install's `alembic/` when `SERVER_ROOT` pointed there and failed for any undeployed migration).

**Why**: the Desk reads a database, never a markdown file (spec §5.3). Work-order and lesson tables are created now so phases 2 and 3 ship no migration.

**Side effects**: none for existing code. `desk_id` is a `desk.yml` key, not a foreign key. All SQL against these tables belongs in `src/desk/store.py`. Rollback: `alembic downgrade -1` on prod first, then remove the file and its history line in one commit.


## 2026-10-29 — audit kinds added by Tier B (recorded here per the whole-branch review)

- `src/audit_log.py` docstring (the audit-kind list this module owns) gained, additively: `provider_refused` + `key`/`file`/`auth_key` and the new kind `settings_override_observed` (E1); `job_cancelled` + `stage` (E3); `result_stamp_failed` (2026-10-28 B3 follow-up); `utility_model_usage` under the synthetic job id `utility` (E7 — `volumes/audit_log/utility.jsonl` is skipped by every JSONL walker because it has no `job_started`, and never ages out of retention; low volume). C14 holds: no existing kind's name or fields changed.

## 2026-10-29 — E8: the rollback rule as a runner-startup check

- `main._check_alembic_history()` compares the live `alembic_version` against `ScriptDirectory`'s walk at startup and refuses to start (`possible_bad_rollback`, exit 1) when the DB is ahead of the scripts on disk — the one thing `alembic/applied_history.txt` + `tests/test_migrations.py` (A1) cannot see from the gate. "Cannot tell" (fresh DB, no table) boots with a warning. Rollback rule unchanged (spec §9): revert application code only; `alembic downgrade -1` on prod BEFORE removing a migration file, then drop its manifest line in the same commit. Owner diagnostic: `scripts/alembic-current-check.sh` (exit 0/1/2).

## 2026-10-22 — Whole-tier review applied: migration 008 `origin_ref` NULL arm for `web`/`scheduler`; opt-in Postgres test round-trips the downgrade

**Agent task**: whole-tier review of `observability/phase-1` (plan "Whole-tier review applied 2026-10-22").
**Files changed**:
- `alembic/versions/008_p0_observability.py` — `_BACKFILL_ORIGIN`'s `origin_ref` CASE gains `WHEN created_by IN ('web', 'scheduler') THEN NULL` before the ELSE. Without it the ELSE (`NULLIF(LEFT(created_by, 64), '')`) stamped the literal `web` / `scheduler` as `origin_ref` on every such row (verified by the reviewer on a throwaway DB), while the docstring, `gateway.jobs.origin_from_created_by` and A2's writers give NULL — `format_job_status` would have printed `origin: web:web` for the ~2456 backfilled rows against `origin: web` for new ones, and the acceptance probe (`origin_ref = ''` = 0) passes either way. Pre-deploy edit of the unapplied file: prod is at 007, no new revision. The comment also records the one non-byte-identical corner (`split_part(…, ':', 2)` untrimmed vs Python's `split(':', 1)[1].strip()`; no producer writes such values).
- `tests/test_migrations.py` — `test_008_origin_backfill_case_matches_origin_from_created_by` pins the new arm and its position before the ELSE; `test_migrations_apply_cleanly` (opt-in `AI_SERVER_RUN_DB_TESTS=1`) now runs `upgrade head → downgrade -1 → upgrade head` — the A1 Accept line as written; the downgrade leg (17 + 4 columns, the table and three indexes) was exercised nowhere on Postgres before. Not run in this session (the dev DSN points at the production cluster); the reviewer ran the same round-trip by hand on a throwaway DB and it is correct.
- Plan A1 Accept line: `+ origin_channel IN ('web','scheduler') AND origin_ref IS NOT NULL` = 0 and the digit-guard probe (`jsonb_typeof(result->'usage') = 'object' AND input_tokens IS NULL` — the guard is row-level: one non-digit value in any of the six usage keys leaves all five token columns NULL for that row).
**Why**: review finding (major): backfilled and fresh rows disagreed on `origin_ref`.
**Side effects**: none at runtime until the deploy applies 008.
**Gotchas discovered**: a textual CASE pin that checks only `NULLIF` fragments does not prove which arm a value reaches — pin the arm AND its order.

## 2026-10-21 — D1: per-schedule audit streams + the `schedule:gap_notified:` key

**Agent task**: Observability Phase 1 re-cut plan D1.
**Files changed**: `src/audit_log.py` — `SCHEDULES_SUBDIR`, `schedule_log_path(schedule_id)`, `append_schedule_event(schedule_id, kind, **fields)`, `read_schedule_events(schedule_id, limit=None)`: streams live at `volumes/audit_log/schedules/<schedule_id>.jsonl` (a SUBDIRECTORY — `runner/audit_index.rebuild_index` globs the top level as job logs; `tests/test_provisioning_gap.py::test_deferred_stream_is_not_indexed_as_a_job`); the record key is `schedule_id`, not `job_id`; docstring gains the `schedule_deferred` kind. `src/db.py` — `KEY_SCHEDULE_GAP_NOTIFIED_PREFIX = "schedule:gap_notified:"` (+ `<slug>:<YYYY-MM-DD>`) and `TTL_SCHEDULE_GAP_NOTIFIED = 129600`. `.context/modules/db/CONTEXT.md` — audit-log section lists the kind and the stream location.
**Why**: a deferral creates no Job, so it has no job log to land in; the schedule-scoped stream is the record `schedule-monitor.sh` (A7) counts and `schedule_adherence` / `/status` read.
**Side effects**: a new directory under `volumes/audit_log/` on the first deferral; no schema change (C14 — existing kinds untouched).
**Gotchas discovered**: none.

## 2026-10-21 — B4 (docs only): `jobs.cli_version` is the lane's CLI, `executor_started.cli_version` the Codex audit field

**Agent task**: Observability Phase 1 re-cut plan B4 Docs-2 (`docs/superpowers/plans/2026-10-21-observability-phase1-recut.md` §6).
**Files changed**: `.context/modules/db/CONTEXT.md` — the 008 column list now disambiguates the two `cli_version`s and says what the two cost columns are reconciled by (`scripts/cost-reconcile.py --db`).
**Why**: B3 stamps `jobs.cli_version` on both lanes (the bundled Anthropic CLI, `2.1.139`, or the Codex CLI's version) while T3's `executor_started` audit record carries its own `cli_version` field — same name, two sources.
**Side effects**: none.
**Gotchas discovered**: none.

## 2026-10-21 — B2 (comment only): `jobs.terminal_reason` vocabulary pointer in `src/models.py`

**Agent task**: Observability Phase 1 re-cut plan B2 (`docs/superpowers/plans/2026-10-21-observability-phase1-recut.md` §6).
**Files changed**: `src/models.py` — the `terminal_reason` column comment says `ok` (the value the runner stamps) instead of `completed` and points at `src/runner/result_capture.py::TERMINAL_REASONS` (15 values, D-P1-1). No column, type or migration change.
**Why**: the ORM comment was the only place that still named a `completed` terminal reason; the vocabulary now has one definition.
**Side effects**: none.

## 2026-10-21 — A7 (docs only): `notifications` writers/readers and who reads `notify_outbox`

**Agent task**: Observability Phase 1 re-cut plan A7, Docs-1 bucket (`docs/superpowers/plans/2026-10-21-observability-phase1-recut.md` §6).
**Files changed**:
- `.context/modules/db/CONTEXT.md` — the `notifications` bullet now names every writer (runner `enqueue_notice` → `pending`; `python -m src.notify send` from the launchd alerters → `sent`/`failed` directly), every drainer, and states that `settings.notify_outbox` is read by the bot and `drain` only (D-P1-10), with the `skipped`/`legacy_mode` semantics.

**Why**: the origin columns and `CHANNEL_NOTIFY_OUTBOX` were already documented by A1/A4; the missing piece was the alert-history contract for rows the bot never touches.

**Side effects**: none (no code).

**Gotchas discovered**: none.

## 2026-10-21 — A6: `settings.notify_outbox` default → True

**Agent task**: Observability Phase 1 re-cut plan A6 (`docs/superpowers/plans/2026-10-21-observability-phase1-recut.md` §6).
**Files changed**:
- `src/config.py` — `notify_outbox` ships `True` now that the bot's `_outbox_listener` consumes the rows (was `False` since A4). `NOTIFY_OUTBOX=0` is the kill switch (D-P1-10): it changes which bot renderer sends job/task cards — never what the runner publishes or writes — and the listener keeps delivering the ops kinds in `legacy_mode`. Flipping it needs a bot-only restart (`launchctl kickstart -k gui/$UID/com.assistant.bot`).

**Why**: spec §9 switch cell for Phase 1; the consumer landed in the same commit.

## 2026-10-21 — A4: `CHANNEL_NOTIFY_OUTBOX` + `settings.notify_outbox` (ships False)

**Agent task**: Observability Phase 1 re-cut plan A4 (`docs/superpowers/plans/2026-10-21-observability-phase1-recut.md` §6).
**Files changed**:
- `src/db.py` — `CHANNEL_NOTIFY_OUTBOX = "notify:outbox"` (pub: body = `notifications.id`; the bot's outbox listener drains on the nudge + a 30 s poll).
- `src/config.py` — `notify_outbox: bool = False` (env `NOTIFY_OUTBOX`), after `max_eval_rounds`. The switch is the BOT's (D-P1-10): read only by `src/gateway/telegram_bot.py` and `src/notify/__main__.py`; the runner and `src/notify/outbox.py` never read it (producers always write the row). A6 flips the default to True in the commit that lands the listener.
- `.context/modules/db/CONTEXT.md` — the channel in the Redis constants list; `notice_queued` / `notice_sent` / `notice_failed` in the audit-kind list.

**Why**: the outbox row is the durable record; the channel is only a nudge (delivery survives a lost publish via the poll). The switch lives in `config` because both the bot and the CLI read it out-of-process.

**Side effects**: none until A5 (producers) and A6 (listener) land.

**Gotchas discovered**: none.

## 2026-10-21 — A3: `KEY_QUOTA_LAST_SOURCE` beside the global quota pair

**Agent task**: Observability Phase 1 re-cut plan A3 (`docs/superpowers/plans/2026-10-21-observability-phase1-recut.md` §6).
**Files changed**:
- `src/db.py` — `KEY_QUOTA_LAST_SOURCE = "quota:last_source"`: `"vendor"` when the global (Anthropic) pause's reset time came from a `RateLimitEvent`, else `"estimated"`. Written by `quota.pause_queue`, read by `quota.last_source`, deleted with the pair (`clear`, auto-resume, corrupt value). Never written for a per-provider lane.
- `.context/modules/db/CONTEXT.md` (Redis keys list).

**Why**: the label is state the bot reads out-of-process, so it lives next to `quota:paused_until` / `quota:last_reason` under the same contract.

**Side effects**: none for existing readers; one more key under the `quota:` namespace.

**Gotchas discovered**: none.

## 2026-10-21 — A1: migration 008 (Observability Phase 1 columns, task origin, notifications outbox) + alembic applied-history manifest

**Agent task**: Observability Phase 1 re-cut plan A1 (`docs/superpowers/plans/2026-10-21-observability-phase1-recut.md` §6; design of record P0 plan Task 1 + Task 18(a), re-cut against the slice's 007).
**Files changed**:
- `alembic/versions/008_p0_observability.py` (new) — revision `008` revising `007`. 17 nullable `jobs` columns (`cli_version`, `lane`, `origin_channel`, `origin_ref`, `origin_thread`, `queue_wait_ms`, `first_event_at`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_1h_tokens`, `cache_write_5m_tokens`, `num_turns`, `duration_api_ms`, `cost_usd_list`, `sdk_cost_usd`, `task_class`), 4 nullable `tasks` columns (`origin_channel`, `origin_ref`, `origin_thread`, `awaiting_since`), table `notifications` (17 columns) with `ix_notifications_status`, `ix_notifications_created_at` and the partial `ix_notifications_pending`. Three backfills (tokens from `result->'usage'`, job origin from `created_by`, task origin from `chat_id`/`thread_message_id`) run only under `if op.get_bind().dialect.name == "postgresql":`.
- `alembic/applied_history.txt` (new) — append-only manifest `001` … `008`, one revision id per line.
- `src/models.py` — `Numeric` import; the 17 `Job` columns after `review_outcome`; the 4 `Task` columns before `created_at`; `class Notification` after `TaskTurn`; docstring `Six tables` → `Seven`, `tokens_used` → `input_tokens/output_tokens`.
- `tests/test_migrations.py` — `test_chain_head_is_007_revising_006` retargeted to `test_head_is_008_revising_007` (via `get_current_head()`); chain floor `>= 5` → `>= 8`; `pre_008_engine` fixture (jobs with the 007 columns + `created_by`/`result`, tasks with `chat_id`/`thread_message_id`, the 006 CHECK); layer 1b-008: `test_008_is_additive_and_leaves_status_check_alone`, `test_models_declare_every_008_column`, `test_008_round_trip_on_sqlite_skips_backfills`, `test_008_backfill_sql_is_dialect_guarded` (AST: every `op.execute` in `upgrade()` sits under the postgresql guard, exactly three), `test_008_origin_backfill_case_matches_origin_from_created_by`; layer 1c: `test_every_revision_in_applied_history_exists_on_disk`, `test_applied_history_matches_disk_chain`, `test_applied_history_ends_at_current_head`.
- `.context/modules/db/CONTEXT.md` — schema 6 → 7 tables, the 008 columns on `jobs`/`tasks`, the `notifications` row, migration list + the manifest rule; `.context/SYSTEM.md` — migrations line (eight files, `notifications` table, manifest rule).

**Why**: columns first so every later Phase-1 task (A2 origin stamps, A4–A6 outbox, B3 result capture) is a small write. 008, not 007: the slice's `007_provider_columns.py` already holds `resolved_provider`/`terminal_reason`/`model_served`, so 008 does NOT re-add them (`op.add_column` would raise `DuplicateColumn` on prod) and the P0 plan's "`resolved_provider` absent" assertion is dropped — the column exists with a backfill and stays. The manifest is born in the same commit as 008 so the layer-1c gate never goes red twice.

**Side effects**: `jobs.status` and its 006 CHECK untouched (done-ness and the terminal reason are columns). `lane`/`task_class`/`first_event_at` stay NULL until Phase 3. Both cost columns, `num_turns` and `duration_api_ms` stay NULL on pre-008 rows (session.py never kept them in `result`; inventing a figure from tokens would put an unaudited number in the column B4's reconcile checks). Codex rows have flat usage and no nested `cache_creation` bucket → 1h/5m NULL, correct. `notifications.actions` is `JSONB().with_variant(JSON(), "sqlite")` and `created_at` defaults to `sa.func.now()` (→ `now()` on Postgres, `CURRENT_TIMESTAMP` on SQLite) so the SQLite layer-1b harness round-trips the DDL. Rollback rule (re-cut plan §4): revert application code by path, never this file; `alembic downgrade -1` on prod BEFORE removing it, and drop its manifest line in the same commit. Nothing writes the new columns yet (A2/B3 stamp them); the ORM `Notification` has no reader until A4.

**Gotchas discovered**: `jobs.result` is JSONB in the DB (001) although models.py declares `JSON` — `->>` works either way; the token backfill guards every value with a digit regex so one odd row cannot fail the migration. On SQLAlchemy 2.0 `sqlalchemy.dialects.postgresql.UUID` IS `sqltypes.UUID`, so the migration's `UUID(as_uuid=True)` compiles on SQLite (CHAR(32)) — no variant needed. `test_migrations_apply_cleanly` (opt-in, throwaway Postgres DB) passed against 008.

## 2026-10-21 — Whole-branch review: `audit_log.py` docstring (additive kinds/fields)

**Agent task**: cross-reference for the runner CHANGELOG entry of the same date (`src/audit_log.py` is the shape of record for audit kinds).
**Files changed**: `src/audit_log.py` (docstring only) — `merge_gate_refused` gains reasons `unparseable_path` (+`lines`) and `diff_too_large` (+`max_chars`); new kind `executor_slot_wait{executor, waited_s, concurrency}`. No kind renamed or reshaped (C14); `.context/modules/db/CONTEXT.md` kind list updated.

## 2026-10-21 — T9: docs, registries, runbook (no code change)

**Agent task**: cross-vendor writer slice T9 (`docs/superpowers/plans/2026-10-21-cross-vendor-writer-slice.md` §5). No file under
`src/` changed.
- `.context/modules/db/CONTEXT.md` § Audit log — lists the kinds the slice
  added (`provider_selected`, `provider_refused`, `executor_started`,
  `turn_completed`, `executor_error`, `merge_gate_verdict`,
  `merge_gate_skipped`, `merge_gate_refused`, `workspace_published`) and the
  additive fields on existing kinds, with the C14 rule (add, never rename or
  reshape); `src/audit_log.py`'s docstring remains the shape of record and
  `tests/test_cross_vendor_docs.py` checks the two agree on those names.

## 2026-10-21 — T6: quota key constants

**Agent task**: cross-vendor writer slice T6. **Files changed**:
- `src/db.py` — `KEY_QUOTA_PAUSED_UNTIL = "quota:paused_until"` and
  `KEY_QUOTA_LAST_REASON = "quota:last_reason"` (the GLOBAL = Anthropic
  pair `runner.quota` had inlined; same strings, INV-12 unchanged) and
  `KEY_QUOTA_PROVIDER_PREFIX = "quota:provider:"` (+ `<p>:paused_until` /
  `<p>:last_reason` — one pair per non-Anthropic provider, never written
  for `anthropic`). No schema change.

## 2026-10-21 — T2: migration 007-lite, provider columns on jobs

**Agent task**: cross-vendor writer slice T2
(`docs/superpowers/plans/2026-10-21-cross-vendor-writer-slice.md` §5).
**Files changed**:
- `alembic/versions/007_provider_columns.py` (new, revises 006) — additive,
  nullable: `jobs.resolved_provider` String(32), `jobs.terminal_reason`
  String(32), `jobs.model_served` String(64). Backfill
  `resolved_provider='anthropic' WHERE resolved_model LIKE 'claude-%'`;
  every other row stays NULL (C12: never a default). `jobs.status` and its
  006 CHECK are not touched. Downgrade drops the three columns.
- `src/models.py` — the same three columns on `Job`, all nullable. Nothing
  writes them yet: T4 stamps `resolved_provider` / `terminal_reason` /
  `model_served` from the dispatch branch; T7 surfaces them.
- `tests/test_migrations.py` — new SQLite layer (1b): the 007 module is
  loaded via `ScriptDirectory` and run under `Operations.context` on an
  in-memory sync SQLite engine (env.py is async-Postgres only; no aiosqlite),
  against a pre-007 `jobs` fixture carrying the 006 CHECK. Asserts head =
  007 revising 006, the ORM widths, backfill (claude-* → anthropic, codex /
  NULL untouched), reflected types == ORM, upgrade → downgrade round-trip
  with the CHECK still enforcing, and that the 007 source never names
  `ck_jobs_status_valid`.

**Why**: the executor dispatch (T4) and quota keys (T6) need a per-job
provider of record and a typed terminal reason; "-lite" because the old
spec's 007 (cost / cache-tier / origin observability columns) stays with
Observability Phase 1.

**How to verify**: `pipenv run pytest -q -p no:cacheprovider
tests/test_migrations.py`; on deploy `alembic upgrade head` then
`psql assistant -c "\\d jobs"` shows the three columns.


## 2026-07-31 — Event-loop circuit breaker key/TTL constants

**Files changed**: `src/db.py` — `KEY_EVENTS_BREAKER = "events:breaker"` and
`TTL_EVENTS_BREAKER = 1800` added beside the runner-heartbeat constants. Set
by the runner's event loop when >= 5 failures in 10 min share one normalized
error signature (key value = the signature); while present, event-trigger
spawning is paused (idle-queue review exempt). 30-min TTL auto-resets the
breaker. See runner CHANGELOG 2026-07-31 for the incident and semantics.


## 2026-07-31 — Runner heartbeat TTL constant

**Files changed**: `src/db.py` — `TTL_RUNNER_HEARTBEAT = 900` added beside
`KEY_RUNNER_HEARTBEAT`; that key's comment corrected (value is epoch seconds,
not ISO — the runner now writes `SET ... EX` so a dead runner's key expires
instead of lingering stale). Part of the runner-liveness work (see runner
CHANGELOG 2026-07-31).

## 2026-07-12 — P2: tasks.plan column + deferred job status

**Files changed**:
- `src/models.py` — `Task.plan` (JSON, nullable): the structured plan from the
  `plan` skill. `JobStatus.deferred`: a job waiting on `payload.depends_on`
  job ids; promoted to `queued` by `runner.plans.promote_deferred_for` (no
  Redis entry until promotion).
- `alembic/versions/005_task_plan.py` — migration for `tasks.plan`.

**Why**: plans and their dependency DAGs need first-class storage; deferred
status lets the queue express "after that one".

**How to verify**: `pipenv run alembic upgrade head`; then
`psql assistant -c "\\d tasks"` shows the `plan` column.

## 2026-07-06 — Runner heartbeat key + health staleness setting

**Files changed**:
- `src/db.py` — new Redis key constant `KEY_RUNNER_HEARTBEAT = "heartbeat:runner"`
  (runner SETs it each loop; `/health` reads it). No schema/migration change.
- `src/config.py` — new setting `runner_heartbeat_stale_seconds` (default 90):
  `/health` returns 503 if the heartbeat is older than this.

**Why**: Supports the external dead-man's-switch (A3). Redis key names live in one
place per the "don't inline channel strings" convention.

**Side effects**: None — additive constant + setting with a safe default.

## 2026-04-20 — Add thread_message_id to tasks table

**Files changed**: `src/models.py`, `alembic/versions/004_task_thread_message_id.py`
**Why**: Telegram threads need a message ID to reply in the correct thread.

## 2026-04-20 — Fix Task.chat_id BigInteger type

**Files changed**: `src/models.py` — Changed `Task.chat_id` from default
`Integer` to explicit `BigInteger`. Telegram chat IDs exceed int32 range.

**Why**: `asyncpg.DataError: value out of int32 range` on task creation.

## 2026-04-20 — Added tasks + task_turns tables for multi-turn interaction

**Files changed**:
- `alembic/versions/003_tasks_table.py` (NEW) — Creates `tasks` and
  `task_turns` tables, adds `task_id` FK column to `jobs`.
- `src/models.py` — Added `Task`, `TaskTurn`, `TaskStatus` models.
  Added `task_id` field to `Job`. Updated docstring (6 tables).

**Why**: Jobs were fire-and-forget. Users couldn't reply to a task's
output or approve completion. Tasks wrap related jobs into a conversation
with turn-by-turn context.

**Side effects**: Existing jobs have `task_id = NULL` (unaffected).
New `/task` commands create a Task automatically.

## 2026-04-18 — Added `proposals` table + Proposal model (Rec 10)

**Files changed**:
- `alembic/versions/002_proposals_table.py` (NEW) — creates `proposals` with
  columns id/proposed_by_job_id(FK→jobs CASCADE)/target_file/change_type/
  rationale/proposed_at/applied_pr_url/applied_at/outcome. Partial index
  `ix_proposals_dedup` on `(target_file, change_type) WHERE outcome IN
  ('pending','rejected')`. Secondary index on `proposed_at`.
- `src/models.py` — added `ProposalChangeType` enum (default-model,
  context-files, frontmatter-tweak, doc-update), `ProposalOutcome` enum
  (pending, merged, rejected, superseded with `is_terminal` property),
  `Proposal` ORM class with relationship to parent Job.

**Why**: Closes the loop on retrospective proposals per
`docs/EVALUATION_2026-04-18.md` § 7 Rec 10. Without this table,
`review-and-improve` could propose the same change month after month
because the PR got ignored ("proposal zombies"). Now each proposal has
tracked state so dedup + fate tracking both work.

**Side effects**: Schema goes from 3 tables to 4. Existing code unaffected.

**Gotchas discovered**: Partial indexes in Alembic are easiest via
`op.execute(...)` with raw SQL — keeps the predicate readable in one place.

## 2026-04-18 — Seeded skills/ subdirectory per Rec 3 (§ 7 Seed module skills/ dirs)

**Change**: This module now has `.context/modules/db/skills/` containing stub `GOTCHAS.md`, `PATTERNS.md`, and `DEBUG.md` files. Stubs were created via `scripts/seed-module-skills.sh`; no source code modified.

**Why**: PROTOCOL.md directs sessions to append learnings to these files, but four of five modules had no skills/ directory at all, discouraging write-backs. Creating the directories with format-header stubs removes the friction and gives future sessions a template to append to. See `docs/EVALUATION_2026-04-18.md` § 7 Rec 3.

**Side effects**: None on module behavior. New lint check `check_module_skills_dirs` in `scripts/lint_docs.py` verifies these files continue to exist.


## 2026-04-16 — Initial bootstrap (Phase 1)

**Agent task**: Create the persistence layer from scratch.

**Files created**:
- `src/config.py` — pydantic Settings, subscription auth only, no API key field
- `src/db.py` — async engine, Redis client, channel/queue constants
- `src/models.py` — 3 ORM models (Job, Schedule, Project) with auto-tuning columns
- `src/audit_log.py` — JSONL append-only per-job event log
- `alembic/env.py`, `alembic/versions/001_initial.py` — initial schema migration

**Why**: Minimal state surface. 3 tables vs the old system's 17. Audit trail
lives on disk (grep-friendly, append-only by construction) rather than in a
DuckDB analytics replica.

**Side effects**: None — new module.

**Gotchas discovered**:
- The `jobs.parent_job_id` self-referencing FK can't be declared inside
  `create_table`; it needs `op.create_foreign_key` in the migration body.
- Composite index `ix_jobs_autotune` on `(resolved_skill, resolved_model,
  resolved_effort, status)` supports the `review-and-improve` monthly query.
