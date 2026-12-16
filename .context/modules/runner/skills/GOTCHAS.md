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

## 2026-12-15 — psr() argument order is sr_hat, sr_star, n_obs, skew, kurt_raw — not positional-obvious

The `psr()` (Probabilistic Sharpe Ratio) helper takes arguments in the order `sr_hat, sr_star, n_obs, skew, kurt_raw`. This order is not intuitive from the function signature alone — `skew` and `kurt_raw` are easy to swap, and `sr_star` (the benchmark SR) is the second argument rather than the last. Callers that pass arguments positionally without naming them risk silently computing the wrong ratio. Always use keyword arguments when calling `psr()` to make intent explicit and catch order mistakes at the call site.

_Evidence: job `015dbaac`_

## 2026-12-15 — Governor self-retractions appear as `cancelled` jobs with error_message, not crash records

When the governor decides mid-execution to retract a job (e.g., safety check fails, quota exceeded, or a guard rejects the task), the job record is written with `status=cancelled` and an `error_message` field explaining the retraction — it does not appear as a crash, exception, or failed audit entry. Debugging workflows that only scan for `status=failed` or look for stack traces will silently miss these retractions. When investigating why a job "disappeared" or produced no output, always check for `status=cancelled` with a non-null `error_message` in the audit log alongside the usual failure modes.

_Evidence: job `4d4f73bb`_

## 2026-12-14 — max_turns truncation leaves partial commits — BACKLOG/CHANGELOG silently skipped

When a job exhausts its `max_turns` budget mid-execution, the agent stops immediately without completing any remaining "before you finish" steps (CHANGELOG update, BACKLOG entry, final commit). The job may appear to have succeeded — tool calls completed, files were edited — but housekeeping commits never landed. Downstream jobs or reviewers then see stale CHANGELOG entries or missing BACKLOG items and cannot tell whether the work was intentionally skipped or truncated. Always structure jobs so CHANGELOG/BACKLOG writes happen as early as possible (not deferred to the very end), or add a post-job hook that checks whether a session's last commit message contains the expected housekeeping tokens and flags the job as `incomplete` in the audit log if not.

_Evidence: job `417ab346`_

## 2026-12-13 — Sibling job dying at max_turns leaves dirty tracked files in shared clone

When a sibling job exhausts its max_turns budget inside a shared git clone (e.g., a project workspace), it terminates mid-edit and leaves modified tracked files behind without committing or stashing them. Any subsequent job that runs in the same clone will see those dirty files in `git status`, and operations like `git pull`, `git checkout`, or `git stash` may fail or silently incorporate the half-finished changes. Always check `git status` at job start in a shared clone and hard-reset or stash unexpected dirty files before proceeding; consider adding a pre-job hook that aborts or alerts when untracked modifications are present in a workspace shared across concurrent or sequential jobs.

_Evidence: job `69047729`_

## 2026-12-06 — "risk-free" is forbidden promise language in atlas report evaluator

The atlas report evaluator (and any skill that scores or narrates investment signals) must never use the phrase "risk-free" to describe a trade, entry, or opportunity. The term carries a specific regulatory meaning and is factually incorrect for any equity, options, or crypto position; its presence in a generated report constitutes a promise that cannot be kept and may mislead downstream decision-making. If the classifier or LLM output contains "risk-free", the evaluator should reject or redact the section and log a `forbidden_language` audit event rather than surfacing the text to the user. Use "low-risk", "defined-risk", or quantified drawdown language instead.

_Evidence: job `ab858b4e`_

## 2026-12-06 — Catch-up sweep fires before auth is restored, burning the schedule budget

When the server restarts after a network or auth outage, the scheduler's catch-up sweep immediately re-enqueues all jobs whose `next_run` is in the past — including jobs that were skipped during the outage. If the outage spanned multiple schedule intervals, every missed firing is queued at once, consuming the job-concurrency budget and flooding the queue before authentication (Cloudflare Access tokens, Telegram, external APIs) has had a chance to re-establish. The result: a burst of jobs that all fail on auth errors, burning retries and potentially locking out subsequent legitimate runs for the remainder of the window. Mitigation: the catch-up sweep should run only after a readiness probe confirms auth credentials are live, or should re-enqueue at most one missed run per schedule (not all), letting subsequent ticks fill in naturally.

_Evidence: job `cc9b090b`_

## 2026-12-05 — Bash heredoc `cat >>` appends fail silently in sandboxed shell; use Read+Edit instead

In Claude Code's sandboxed shell environment, `cat >> file` and heredoc-based append commands (`cat >> file <<'EOF' … EOF`) may complete with exit code 0 but write nothing — the file is unchanged and no error surfaces. This silent no-op is a sandbox I/O restriction, not a permissions error. Any session that relies on shell-level file appends to update skills files, changelogs, or config will appear to succeed but leave the target file untouched. Always use the Read tool followed by the Edit tool to append content to existing files; never use shell redirection for file mutation in this environment.

_Evidence: job `ccd92021`_

## 2026-12-03 — Jobs hitting the turn cap show status=completed with no error, silently losing all work

When the Claude SDK exhausts its `max_turns` budget mid-task, the runner catches the resulting exception and writes the job status as `completed` to the database. However, the job's actual work (code changes, commits, file writes) may never have been pushed or even committed — the agent was cut off before its finishing steps. Downstream consumers (audit log, task summaries, the Telegram notification) all see `completed` and assume success. Always check `TASK_COMPLETE` / `TASK_QUESTION` markers in the job's final message text; absence of either in a `completed` record is a strong signal the job was truncated. Future mitigation: treat max-turns exhaustion as a distinct terminal status (e.g. `truncated`) so callers can distinguish it from genuine completion.

_Evidence: job `e9ef22f2`_

## 2026-12-02 — Reconciliation marks job failed but orphans its subprocess, causing concurrent duplicate processes

When the runner restarts while a job's Claude CLI subprocess is still running, startup reconciliation marks the in-flight job row as `failed` in the DB but does NOT send SIGTERM to the underlying process. The orphaned subprocess keeps running, working the same project state as whatever replacement job was enqueued by the event trigger or scheduler. Two concurrent workers then race on git push, the alpha-research dispatch guard, and any other single-writer resource — a genuine double-write collision risk. Detection: after any reconciliation-triggered failure, run `pgrep -af claude` and check argv for the failed job's UUID alongside any healthy running job. Mitigation (pending server-patch): reconciliation should best-effort `kill -TERM` any subprocess whose argv carries the failing job's UUID before flipping the row to `failed`.

_Evidence: job `713a48c6`_

## 2026-12-02 — Two packages named `adapters` cause silent import clash in project workspaces

If a project workspace contains a top-level `adapters/` directory or Python package alongside the server-level `src/adapters/` package, Python's import resolver will silently pick one over the other depending on `sys.path` ordering. The result is an import that succeeds at the REPL but pulls in the wrong module — no `ImportError`, no traceback, just subtly wrong behavior. This bit a hosted project that added its own `adapters/` layer: server-level code imported into the project context started using the project's empty stub instead of the real implementation. Mitigation: always use fully-qualified paths (`from src.adapters.xxx import yyy`) in server code, and add a `lint_docs` / import-graph check that flags any new project-level directory whose name collides with a top-level name under `src/`.

_Evidence: job `9b054081`_

## 2026-12-02 — Project subpackage named `adapters/` shadows the shared `adapters` package

If a project (e.g. a hosted app under `projects/`) contains its own `adapters/` subdirectory or Python package, Python's import system will resolve `import adapters` to that local package rather than the shared server-level `adapters` package. This causes `ImportError` or silent wrong-module imports that are hard to trace because the local name looks identical. When a project's code imports from `adapters`, always use fully-qualified paths (e.g. `from src.adapters.xxx import yyy`) or rename the project-level package to avoid shadowing. Check for shadowing whenever a project adds a new top-level directory whose name matches any module under `src/`.

_Evidence: job `189a1b0d`_

## 2026-11-30 — Schedule monitor duty 5c passes on zero-token (no-op) completions

The schedule monitor's duty-5c check (which verifies that a scheduled job produced meaningful output) passes even when the job completed with zero tokens consumed — a no-op run where the agent exited immediately without doing any work. Zero-token completions are indistinguishable from genuine completions at the status level because both record `completed` in the DB. If duty-5c relies solely on status or exit code, it will silently green-light hollow runs. Any no-op detection must inspect token usage (input+output tokens both zero) or the absence of a `TASK_COMPLETE` marker in the final message.

_Evidence: job `b86b8701`_

## 2026-11-21 — A max_turns-killed job is recorded `completed` in the DB but pushed nothing

When the Claude SDK exhausts its `max_turns` budget mid-task, the runner catches the resulting exception and writes the job status as `completed` to the database. However, the job's actual work (code changes, commits, file writes) may never have been pushed or even committed — the agent was cut off before its finishing steps. Downstream consumers (audit log, task summaries, the Telegram notification) all see `completed` and assume success. Always check `TASK_COMPLETE` / `TASK_QUESTION` markers in the job's final message text; absence of either in a `completed` record is a strong signal the job was truncated. Future mitigation: treat max-turns exhaustion as a distinct terminal status (e.g. `truncated`) so callers can distinguish it from genuine completion.

_Evidence: job `9e5047be`_

## 2026-11-01 — sed on a ledger file silently damages prior entries (stray address range)

When using `sed` to append or insert lines in a structured ledger file (e.g. a JSONL audit log or a Markdown skills file), a stray address range (e.g. `/pattern/,/end/`) can silently match and mutate earlier entries that share tokens with the pattern. The symptom is corrupted prior entries with no error output — `sed` exits 0. Always prefer the `Edit` tool for structured files, or use `>>` append-only for unstructured logs. Never use `sed` with address ranges on files that contain repeated structural tokens.

_Evidence: job `7012fded`_

## 2026-11-01 — Idle cooldown anchors on completed_at with no created_by predicate — scheduled rows do not reset it

The idle-cooldown query that decides whether the runner should pause between jobs anchors on `jobs.completed_at` but applies no `created_by` predicate. Rows inserted by the scheduler (`created_by = 'scheduler'`) therefore count against the cooldown window even though they represent automated background work, not interactive load. The practical consequence is that a burst of scheduled jobs (e.g. hourly atlas-report + market-check firing together) can hold the cooldown open indefinitely, starving interactively-submitted jobs. Any fix to the cooldown logic must either exclude `scheduler`-origin rows from the anchor query or use a separate idle-signal channel (e.g. a Redis key set only by interactive completions).

_Evidence: job `906c469a`_

## 2026-11-01 — gate() returns ok=True unconditionally when portfolio data arrives after gate evaluation

`gate()` evaluates conditions at call time using whatever data is present in the context at that moment. When portfolio data (positions, balances, prices) is fetched or computed after `gate()` is called, the gate never sees that data and returns `ok=True` by default — it cannot block on facts it has not observed. This means a gate that is intended to prevent execution when portfolio state fails a condition will silently pass if the state check is deferred. Always fetch and validate all prerequisite data before calling `gate()`, not after.

_Evidence: job `cf36ac73`_

## 2026-10-31 — `jobs.num_turns` does not measure actual reasoning depth

`jobs.num_turns` counts conversation turns (message pairs), not the amount of reasoning, tool calls, or work done per turn. A job with 3 turns may have performed dozens of tool calls and deep analysis, while a job with 20 turns may have done trivial work. Do not use `num_turns` as a proxy for job complexity, cost, or effort when auditing or comparing jobs. Use token counts or tool-call counts from the audit log instead.

_Evidence: job `2e67bdc5`_

## 2026-10-26 — Heredoc containing a protected path literal triggers the write guard

When writing a shell heredoc (or any multi-line string) that contains the server root path as a literal substring, the runner's write guard pattern-matches against the raw text and blocks the operation, even though the heredoc itself is not being written to that path. The guard sees the protected path token inside the content and raises regardless of destination. Workaround: write the content with the Edit tool (which targets the destination path directly and only checks the destination, not the payload) or split the literal string so it is never present verbatim in the shell command text.

_Evidence: job `8f0dc3aa`_

## 2026-10-26 — Right-edge partial fold re-scores every run, making its metric movement non-evidence

When a walk-forward engine uses `MIN_FOLD_OBS < test_days`, the trailing (right-edge) block is admitted as soon as it reaches the minimum threshold and continues accumulating bars until it fills to the full fold length. Every sweep re-scores that block with more data, so a week-over-week change in its Sharpe or other metric is the engine mechanic, not new information about the strategy. Before reporting "the worst fold deepened", check `n_obs` on that fold: if it is still below `test_days`, the move is a partial-fold artifact carrying `sqrt(test_days/n_obs)` times the sampling noise of a full fold. The same applies to any metric derived from the partial fold (e.g. worst-fold DSR contribution). Filed from atlas quant desk run 8 (donchian_breakout: 35 obs/−0.1278 → 41 obs/−0.1741, same start date, `MIN_FOLD_OBS=30` vs `test_days=60`).

_Evidence: job `02af5b87`_

## 2026-10-21 — Outbox cards for child jobs: inherit the parent's ref and thread, not just its channel (A5)

**Symptom.** Spec §4.2 says a dispatch-MCP / escalation / evaluator child
"inherits the parent's eligibility", and the P0 design expresses that as
`effective_origin_channel(own, parent)` on the CHANNEL alone. But
`build_job_notice` turns a `telegram` channel into `target=origin_ref`
(the chat id), and a child's own `origin_ref` is its `created_by`
(`dispatch-mcp`, `escalation:<job8>`) — so a child of a Telegram launch
would have been addressed to chat `dispatch-mcp` and failed every send.

**Fix.** `main._enqueue_job_notice` copies the parent's
`origin_ref`/`origin_thread` whenever the channel it passes is not the
child's own. Pinned by
`tests/test_notify_runner_hooks.py::TestEnqueueJobNotice::test_child_inherits_parent_channel_and_target`
(`target == "123"`, `thread == "777"`). When you add another inherited
field, carry the addressing columns with it.

**Second trap, same task.** `test_switch_is_not_read_by_the_runner` is a
plain token scan over `src/runner/**/*.py` for the setting's name — a
docstring that merely names the kill switch fails it. Say "the kill switch"
under `src/runner/`.

## 2026-10-21 — Per-provider lane holds: what holds a job and what does not (T6)

**Pattern.** A paused NON-Anthropic lane does not stop the job loop (only
the global `quota:paused_until` does). Its jobs are held in
`main._process_job` BEFORE the row is flipped to `running`: no DB write,
no slot, no process; the id comes back at the queue TAIL after
`hold_delay(until, now)` (≤ 30 s) from a slot-free task. Three traps:

1. **The lane is decided by the `resolved_provider` stamp first, then by
   `preresolve_provider`** — which uses the RULE router only. A task-kind
   job whose Codex-pinned skill came from the LLM router is NOT held on its
   first pop (it runs, the executor hits the 429, the session's stamp is
   written, and every later pop holds it). Do not "fix" this by calling
   the LLM router in the hold path: it is not cheap and the hold runs on
   every pop of every job.
2. **`job_held` is written once per (job, pause window)** (`_held_audited`,
   in-process memory). A held job cycles every 30 s; auditing each cycle
   would write ~120 lines per job per hour. A runner restart re-audits
   once — that is fine.
3. **A held job sits as `status=queued` with no Redis entry for up to 30 s.**
   Graceful shutdown cancels the delayed pushes (they RPUSH immediately in
   `finally`); a crash leaves it to `requeue_stranded_queued()` at the next
   startup. Do not add a "queued row with no Redis entry = bug" check that
   fires inside that window.

Lifting a lane by hand is `/resume <provider>`; bare `/resume` is still the
global pause only. Tests: `tests/test_quota.py` (TestHeldJob,
TestCodexRateLimited).

## 2026-10-30 — Bash cwd leaks across tool calls in a session — use absolute paths always

The shell working directory set by one Bash tool call persists into all subsequent calls within the same session. A `cd` in an early step will silently alter the resolution of any relative path used later, causing file reads, git commands, and script invocations to target unintended locations. Always construct paths using absolute references (e.g. `$SERVER_ROOT/...`, `$(pwd)` captured once at session start, or hardcoded `/Users/...` roots) rather than relative paths. Relative paths after a `cd` are especially treacherous inside subagent-driven jobs where the `cd` and the relative path use appear in different tool calls with no visible coupling.

_Evidence: job `d70e8605`_

<!-- Append entries below this marker. Do not delete the marker. -->
<!-- APPEND_ENTRIES_ABOVE -->

## 2026-12-04 — Read-only connector jobs cannot write plan files despite plan mode instructions

Jobs that run with a read-only MCP connector configuration (e.g. a `_learning_apply` or audit job whose tool permissions exclude Write/Edit) cannot create or update plan files even when the skill's instructions explicitly direct the agent to write a plan. The agent enters plan mode, drafts a plan, and then silently fails the write step — the job may still complete successfully from the runner's perspective because no exception is raised. If a job's skill requires writing files, verify the connector or tool permissions include Write and Edit before dispatching; a read-only connector that attempts a write will produce a `TASK_COMPLETE` with no actual file change.

_Evidence: job `138eb523`_

## 2026-12-02 — URL-literal tripwire fires on XML namespace constants in source code

The runner's URL-literal safety guard pattern-matches against raw text in tool call payloads. Source files that define XML namespace constants (e.g. `xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"`) contain URL-shaped strings that trip the guard even though those strings are code data, not network destinations. The symptom is a blocked Read or Edit on a file with XML namespace declarations, with no obvious URL being "used." Workaround: use the Edit tool targeting the file directly (the guard checks destination, not payload content) or temporarily suppress the specific pattern if the false positive is confirmed. When adding new URL-literal rules to `guards.py`, anchor them tightly (e.g. require `http(s)://` followed by a hostname that is not `www.w3.org` or other well-known schema namespaces).

_Evidence: job `231bff1d`_

## 2026-12-01 — Errored SDK launches are written as status='completed', not status='error'

When the Claude SDK encounters an error during job launch (e.g. a malformed prompt, a tool registration failure, or an SDK-level exception before the first turn), the runner may still record the job as `status='completed'` rather than `status='error'` or `status='failed'`. This happens because the error surfaces as a `ResultMessage` with banner text rather than an unhandled exception, so the normal completion path runs. Downstream consumers (audit log, schedules, Telegram) all see `completed` and assume success. Detection: check for zero usage tokens combined with an error-shaped summary, or look for the absence of `TASK_COMPLETE` / `TASK_QUESTION` markers in the final message text. The existing `is_api_terminal_summary` + `usage_is_empty` two-signal classifier in `session.py` is the intended mitigation — verify its regex covers SDK launch error banner variants when new failure modes appear.

_Evidence: job `0e08f0dd`_

## 2026-11-21 — `max_turns`-killed jobs land as `status=completed`, not `failed`

When the Claude CLI exhausts its `max_turns` budget, it exits cleanly and emits a normal `ResultMessage` — the runner records the job as `completed` and never triggers `on_failure` escalation. The symptom is a job whose summary ends mid-task ("Now run the full test suite:" or similar) with no commit or push, yet `jobs.status = completed` and `schedules.last_run_at` advances normally. The two-signal `is_api_terminal_summary` classifier does NOT catch this case because the summary is real prose with real usage. Detection: check `jobs.terminal_reason = 'max_turns'` (stamped by the executor when `ResultMessage.stop_reason == 'max_turns'`) or count `tool_use` events in the audit log — exactly `max_turns` events means the ceiling was hit. Mitigation: raise `max_turns` in the skill's frontmatter; reorder the skill so irreversible outputs (commit, push) happen before documentation/cleanup steps.

_Evidence: job `60c72485`_

## 2026-11-01 — Skill GOTCHAS.md lives in the workspace integration path, not the production ai-server path

When a `_learning_apply` job targets `module=runner, category=GOTCHA`, the correct file is `.context/modules/runner/skills/GOTCHAS.md` relative to the server root. On the production machine this resolves to `/Users/alfredbot.ai.butler/Library/Application Support/ai-server/.context/modules/runner/skills/GOTCHAS.md`. A session that mistakes the workspace integration path (e.g. a Codex clone under `volumes/workspaces/`) for the production ai-server path will write the entry to the wrong location and the commit will not appear in the learning history. Always verify `SERVER_ROOT` resolves to the production checkout before appending.

_Evidence: job `61a7a498`_

## 2026-11-01 — Kalshi API canonical base URL changed to external-api.kalshi.com

The Kalshi REST API's canonical base URL is `https://external-api.kalshi.com/trade-api/v2`, not the older `https://trading-api.kalshi.com/trade-api/v2` or demo variants. Any skill, script, or project config that hard-codes the old hostname will receive 4xx/connection errors without a clear message pointing at the URL change. Update all `KALSHI_BASE_URL` references and any hardcoded URLs in project skills to use `external-api.kalshi.com`; verify with a `/v2/exchange/status` probe before relying on further endpoints.

_Evidence: job `c872d7dc`_

## 2026-10-31 — `mmcore check --active-cycles` cap is per-bucket, not global

The `--active-cycles` flag on `mmcore check` enforces a concurrency limit per strategy bucket (e.g. per ticker or per timeframe), not across the entire portfolio run. A check that returns "at cap" for one bucket does not block dispatch for other buckets; each bucket's cap is evaluated independently. Callers that treat a single "at cap" response as a global stop signal will skip valid dispatches in unrelated buckets. Always iterate all buckets and check each independently before concluding that no new cycles can start.

_Evidence: job `a8b1a488`_

## 2026-10-22 — Heredoc content triggers safety pattern block on keywords like "kill"

When a job's prompt or a heredoc passed to the Claude CLI contains words that match the runner's safety-pattern filter (e.g. "kill", "destroy", "rm -rf"), the runner may reject or block the job before it reaches Claude. This can cause confusing silent failures where the job never starts. Audit the prompt content for flagged keywords and rephrase or escape them if the block is a false positive; alternatively, check `guards.py` to see the full pattern list and whether an exemption applies.

_Evidence: job `b09d0fcb`_

## 2026-10-22 — Requeued jobs reuse session_id, causing Claude CLI rejection on restart

When a job is requeued (e.g., after a runner crash or stranded-job recovery), the existing `session_id` is preserved in the database row. The Claude CLI rejects a resume attempt if the session is no longer active in its internal state, producing a cryptic error rather than starting fresh. The fix is to clear `session_id` (set to `NULL`) when transitioning a job back to `queued` status so the executor always spawns a new session. Reuse of a stale session_id is especially likely with `requeue_stranded_queued()` at startup — any job that was mid-flight when the runner crashed will have a dead session_id that the new Claude CLI process knows nothing about.

_Evidence: job `31d7a58b`_

## A Codex job that passed the pre-push gate can still FAIL with `publish after LGTM failed: git push rejected` (2026-10-21, T5)

`workspaces.publish_workspace` makes ONE push attempt and never rebases or
forces: if the remote moved between the clone and the push (another job,
the owner's laptop), the reviewed commit stays in the KEPT clone
(`volumes/workspaces/<job8>-<name>/`, audit `workspace_published{ok:false,
commit}`), the job ends `terminal_reason=publish_failed` (`job_failed
error_category=publish_failed`; review round 1 — it was `api_error`, which
hid "approved but rejected" behind vendor errors) and nothing is synced. A
rebase would change the base of a diff Anthropic already
approved, so it is deliberately not automated. Recovery is the owner's:
`git -C <clone> pull --rebase origin <branch> && git push`, or re-run the
job. Also: the gate's diff is `git diff <base_sha>` + untracked, so a job
that `git commit`s on its own is reviewed all the same and gets an empty
provenance commit (trailers) on top — never an amend. The commit is made
with `--no-verify` (a clone has no hooks anyway; a canonical's
`core.hooksPath` would otherwise run the owner's hooks on a job's behalf).

## A Codex diff touching `.claude/`, `AGENTS.md`, `CLAUDE.md`, `.github/` … is refused with NO reviewer run (`merge_gate_refused`) (2026-10-21, T5 review round 1)

`review.gate_path_denials` runs before `run_code_review`: any path under
`.claude/ .codex/ .git/ .githooks/ .github/`, the files `.gitmodules
.gitattributes .gitconfig .mcp.json`, or any `AGENTS.md`/`CLAUDE.md` fails
the job as `ReviewBlocked(verdict="blocker", denied_paths=[…])` — audit
`merge_gate_refused{reason=denied_path, paths}`, no `code_review_done`, no
`merge_gate_verdict`. These files are *instructions or executable config*
for the next agent that opens the checkout (Claude Code hooks run as the
owner; Codex reads AGENTS.md; every Anthropic project session loads
CLAUDE.md), so a prompt-injected job must not be able to push them through
one reviewer's judgement. Legit edits to them go through an Anthropic lane.
Related: the reviewer itself now runs with `setting_sources=[]` — it would
otherwise have loaded the clone's `.claude/settings.json` hooks before
reading the diff. Also: a slug-less `codex/…` job (generic task, router
miss, missing project dir) is `ProviderRefused` naming D-A *by canonical
path* — its canonical is `settings.server_root`, i.e. this repo, and the
publish path would push to `origin/main`; `ROUTER_CODE_SERVER_PROVIDERS`
is the only way through.

## Non-Anthropic lanes do not run belt 2 (`post_review`) — look at `merge_gate_verdict` instead (2026-10-21, T5)

`main._maybe_review` audits `post_review_skipped{reason=pre_push_gate}` for
every non-Anthropic job: the pre-push gate (same fixed Anthropic reviewer,
same `run_code_review`) already graded the diff before the push, and its
verdict is stamped as `jobs.review_outcome` and audited as
`merge_gate_verdict`. `/status` and the retrospective read the column as
usual; the `reason` differs from the Anthropic lanes' `stale_head|no_diff|
timeout` so the two belts never get conflated in sweeps.


## A schedule row's `{"model": "codex/…"}` is refused when the skill pins an Anthropic model (2026-10-21)

`session.lane_refusal` honours a `payload.model` that moves an
Anthropic-pinned skill to another provider ONLY from an owner origin
(`created_by` = `telegram:*`, `web`, `cli`). The scheduler's `created_by` is
`scheduler`, so a schedule payload override of e.g. `atlas-report`
(`model: claude-opus-4-8`) fails with `provider_refused … only the owner
(telegram/web/cli) may override it`. That is by design (plan T4: an
autonomous origin — scheduler, escalation, dispatch MCP, event trigger —
must not be able to retarget a pinned skill onto a vendor lane). To
"schedule routines using other agents": pin `model: codex/<id>` in the
skill's own frontmatter (then `reason=pin`), or schedule a skill with no
`model:` pin. The refusal audit names the origin and the pin.

## Non-Anthropic lanes keep their clone and never ff-sync (T4, 2026-10-21)

After a successful Codex job `run_session` does NOT call
`workspaces.sync_canonical` and passes `keep=True` to
`cleanup_workspace` — the executor cannot push (network off, no
credentials), so the edits sit uncommitted in
`volumes/workspaces/<job>…` until the T5 pre-push Anthropic gate commits
and syncs them. Until T5 lands, a completed Codex job's work is only in
that clone (audit `note` names the path); `server-upkeep` prunes old
workspaces, so do not expect it to survive a week. Also: `learning`'s
Write/Edit gate will not fire for Codex jobs (its writes are audited as
`Bash` `command_execution`); decide modified files from `git status
--porcelain` in the clone. And `post_review` (belt 2, `_maybe_review`) is a
`stale_head` no-op for every completed Codex job until T5: it resolves the
CANONICAL cwd, whose HEAD predates the job because nothing was synced, so
each such job logs `post_review_skipped reason=stale_head` plus the
"canonical sync failed or nothing committed" WARNING — expected noise, not
a fault; T5 must either point `_maybe_review` at the kept clone for
non-Anthropic providers or make the pre-push gate the review of record.

## Non-Anthropic failures are terminal on every path — do not "fix" the missing escalation (review round 1, 2026-10-21)

A Codex job that times out at main's ceiling, crashes before the executor
process starts (`CodexNotFound`, bad sandbox), or dies in a generic
exception stamps `terminal_reason=timeout|api_error`, audits a `note`, and
STOPS — `main._non_anthropic_lane(job)` short-circuits `_maybe_escalate`
in the `asyncio.TimeoutError` and generic `Exception` branches. This is
deliberate (T4 note 4): the skill's `on_failure` target is an Anthropic
model, and escalating would silently re-run the job on another vendor.
The 2026-08-07 "timeouts must escalate" contract
(`tests/test_timeout_escalation.py`) still holds for Anthropic jobs and for
jobs that died before the session stamped `resolved_provider`. T6 adds the
per-provider `rate_limited` hold + front-requeue, which is the retry story
for these lanes.

## 2026-10-21 — Codex writes files through `Bash`, so the Write/Edit gates do not see them

**Trap**: `learning.should_extract` (and anything else keyed on
`tool_use.tool_name in ("Write", "Edit")`) decides "this job modified
files" from tool kinds. The recorded Codex fixture
(`tests/fixtures/codex/command_and_file.jsonl`) shows the CLI writing a file
with `printf ... > hello.txt` inside a `command_execution` item, which the
executor audits as `tool_use{tool_name:"Bash"}` — only `file_change` items
become `Edit`. The C14 shapes are honoured; the semantic gate silently
misses most Codex edits.

**Rule**: for non-Anthropic executors, derive "modified files" from
`git status --porcelain` in the per-job clone (T4/T5), never from tool
kinds. Related: `ExecResult.model_served` is None unless the stream carried
a `model` field — do not read a None there as "same as requested".

## 2026-10-21 — `codex exec` blocks on a piped stdin, and a zero exit proves nothing

**Trap**: `codex exec` treats whatever arrives on stdin as additional
instructions and waits for EOF before starting; a job spawned with
`stdin=PIPE` (or inheriting the runner's) hangs until the session timeout
(probe #1, 2026-10-21: 90 s of nothing). Separately, the CLI can exit 0
with no `turn.completed` event (e.g. an early auth/config failure printed
to stderr), so "exit code 0 and some stdout" is not a finished turn.

**Rule**: `src/runner/executors/codex_cli.py` always passes
`stdin=asyncio.subprocess.DEVNULL` and classifies any stream that ends
without `turn.completed` as `terminal_reason=api_error` whatever the exit
code. Also: `settings.codex_bin` set to a path that does not exist is
`CodexNotFound` (fail closed) — it never falls through to PATH or the
ChatGPT.app bundle, so a typo in `.env` surfaces as a refused job, not a
different binary. The bundle binary
(`/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex`) is
not on PATH under launchd, which is why discovery ends there.

## 2026-08-21 — `ResultMessage.is_error` is NOT a reliable "session succeeded" flag

**Trap**: The bundled Claude CLI, on an Anthropic-side 5xx (e.g. 529
Overloaded) or a request timeout, emits the failure as a plain `TextBlock`
inside an `AssistantMessage` — the visible "API Error: 529 Overloaded. This
is a server-side issue, usually temporary — try again in a moment. ..."
banner — and then returns a `ResultMessage` whose `usage` dict is all
zeros AND whose `is_error` is NOT usefully set (either False or the
session's earlier is_error-and-no-text guard doesn't trip because there IS
text, just error text).

**Where it bit us**: Job 143c8cfb (atlas-evaluate, 2026-08-17 13:48Z) ran
200s, its summary was verbatim the 529 banner above, and it was recorded
as `completed`. Because it did not fail, `escalation.on_failure` never
fired, no self-diagnose was enqueued, `schedules.last_run_at` looked
healthy, and the Telegram summary looked normal. The atlas governor was
silently dark for 10 days as a result.

**Fix**: `runner/session.py` now runs a two-signal shape check in
`_run_in_process` before returning: `is_api_terminal_summary(summary)`
(banner-shape regex anchored to start-of-string, 800-char cap) AND
`usage_is_empty(usage)` (all four token counters zero). When both hold,
raise RuntimeError; the existing `_process_job` exception path fails the
job and calls `_maybe_escalate`. Two signals, not one, keeps the classifier
conservative — a self-diagnose report that mentions "API error" in its
prose is not caught (it will have real usage and/or exceed the length
cap).

**For future work here**: any new "did the session succeed?" logic must
inspect the final-text SHAPE + `usage` shape, not just `ResultMessage.is_error`.
The `is_error` field is best-effort on the SDK side.

**Regression pin**: `tests/test_api_terminal.py::TestIsApiTerminalSession::test_job_143c8cfb_full_shape_classified`
tests the verbatim (summary, usage) pair from job 143c8cfb.

## 2026-08-21 — Event-trigger dedup: filter by Job.kind, not Job.resolved_skill

**Trap**: `Job.resolved_skill` is NULL for every queued job. The runner only
populates `resolved_skill` when it *starts* running a job (via `_process_job`
after the router resolves the skill). Any DB query that filters by
`resolved_skill == "self-diagnose"` (or any other skill name) SILENTLY MISSES
every queued instance of that skill.

**Where this bit us**: `src/runner/events.py` `_check_skill_failures` and
`_check_project_health` both used
`Job.resolved_skill == "self-diagnose"` for their dedup lookback. Between the
first event-triggered enqueue and the runner picking that job off the queue
(a 20-min window at MAX_CONCURRENT_JOBS=4 saturation), each 60-s event cycle
saw ZERO existing diagnoses for the same target and re-enqueued. On
2026-08-21 06:34–06:36Z this spawned six duplicates (three per project) for
baseball-bingo + atlas from one cadence-slip false-positive.

**Fix**: filter by `Job.kind == "self-diagnose"`. `kind` is set at INSERT in
`gateway/jobs.py:enqueue_job` and is never NULL — visible to dedup the moment
the row commits.

**Rule of thumb**: any dedup / rate-limit / "already-enqueued?" query in the
event loop, scheduler, or an escalation guard MUST filter on `Job.kind`, not
`Job.resolved_skill`. Use `resolved_skill` only when you actually need the
router's decision (retrospective, learning classifier, review dedup on
completed work). Corollary: this also means `Job.kind` stores whatever string
the caller passes (usually the hyphenated skill slug — the `JobKind` enum's
underscore values are NOT the source of truth for dedup filters; match the
literal that `enqueue_job(kind=...)` writes).

_Evidence: recurrence #92 of the "project 'X' unhealthy 20+ min but actually
up" false positive (docs/TROUBLESHOOTING.md line 1175). Fix commit lands on
`server-patch/events-dedup-by-kind`._

## A Codex job that passed the pre-push gate can still FAIL with `publish after LGTM failed: git push rejected` (2026-10-21, T5)

`workspaces.publish_workspace` makes ONE push attempt and never rebases or
forces: if the remote moved between the clone and the push (another job,
the owner's laptop), the reviewed commit stays in the KEPT clone
(`volumes/workspaces/<job8>-<name>/`, audit `workspace_published{ok:false,
commit}`), the job ends `terminal_reason=publish_failed` (`job_failed
error_category=publish_failed`; review round 1 — it was `api_error`, which
hid "approved but rejected" behind vendor errors) and nothing is synced. A
rebase would change the base of a diff Anthropic already
approved, so it is deliberately not automated. Recovery is the owner's:
`git -C <clone> pull --rebase origin <branch> && git push`, or re-run the
job. Also: the gate's diff is `git diff <base_sha>` + untracked, so a job
that `git commit`s on its own is reviewed all the same and gets an empty
provenance commit (trailers) on top — never an amend. The commit is made
with `--no-verify` (a clone has no hooks anyway; a canonical's
`core.hooksPath` would otherwise run the owner's hooks on a job's behalf).

## A Codex diff touching `.claude/`, `AGENTS.md`, `CLAUDE.md`, `.github/` … is refused with NO reviewer run (`merge_gate_refused`) (2026-10-21, T5 review round 1)

`review.gate_path_denials` runs before `run_code_review`: any path under
`.claude/ .codex/ .git/ .githooks/ .github/`, the files `.gitmodules
.gitattributes .gitconfig .mcp.json`, or any `AGENTS.md`/`CLAUDE.md` fails
the job as `ReviewBlocked(verdict="blocker", denied_paths=[…])` — audit
`merge_gate_refused{reason=denied_path, paths}`, no `code_review_done`, no
`merge_gate_verdict`. These files are *instructions or executable config*
for the next agent that opens the checkout (Claude Code hooks run as the
owner; Codex reads AGENTS.md; every Anthropic project session loads
CLAUDE.md), so a prompt-injected job must not be able to push them through
one reviewer's judgement. Legit edits to them go through an Anthropic lane.
Related: the reviewer itself now runs with `setting_sources=[]` — it would
otherwise have loaded the clone's `.claude/settings.json` hooks before
reading the diff. Also: a slug-less `codex/…` job (generic task, router
miss, missing project dir) is `ProviderRefused` naming D-A *by canonical
path* — its canonical is `settings.server_root`, i.e. this repo, and the
publish path would push to `origin/main`; `ROUTER_CODE_SERVER_PROVIDERS`
is the only way through.

## Non-Anthropic lanes do not run belt 2 (`post_review`) — look at `merge_gate_verdict` instead (2026-10-21, T5)

`main._maybe_review` audits `post_review_skipped{reason=pre_push_gate}` for
every non-Anthropic job: the pre-push gate (same fixed Anthropic reviewer,
same `run_code_review`) already graded the diff before the push, and its
verdict is stamped as `jobs.review_outcome` and audited as
`merge_gate_verdict`. `/status` and the retrospective read the column as
usual; the `reason` differs from the Anthropic lanes' `stale_head|no_diff|
timeout` so the two belts never get conflated in sweeps.


## A schedule row's `{"model": "codex/…"}` is refused when the skill pins an Anthropic model (2026-10-21)

`session.lane_refusal` honours a `payload.model` that moves an
Anthropic-pinned skill to another provider ONLY from an owner origin
(`created_by` = `telegram:*`, `web`, `cli`). The scheduler's `created_by` is
`scheduler`, so a schedule payload override of e.g. `atlas-report`
(`model: claude-opus-4-8`) fails with `provider_refused … only the owner
(telegram/web/cli) may override it`. That is by design (plan T4: an
autonomous origin — scheduler, escalation, dispatch MCP, event trigger —
must not be able to retarget a pinned skill onto a vendor lane). To
"schedule routines using other agents": pin `model: codex/<id>` in the
skill's own frontmatter (then `reason=pin`), or schedule a skill with no
`model:` pin. The refusal audit names the origin and the pin.

## Non-Anthropic lanes keep their clone and never ff-sync (T4, 2026-10-21)

After a successful Codex job `run_session` does NOT call
`workspaces.sync_canonical` and passes `keep=True` to
`cleanup_workspace` — the executor cannot push (network off, no
credentials), so the edits sit uncommitted in
`volumes/workspaces/<job>…` until the T5 pre-push Anthropic gate commits
and syncs them. Until T5 lands, a completed Codex job's work is only in
that clone (audit `note` names the path); `server-upkeep` prunes old
workspaces, so do not expect it to survive a week. Also: `learning`'s
Write/Edit gate will not fire for Codex jobs (its writes are audited as
`Bash` `command_execution`); decide modified files from `git status
--porcelain` in the clone. And `post_review` (belt 2, `_maybe_review`) is a
`stale_head` no-op for every completed Codex job until T5: it resolves the
CANONICAL cwd, whose HEAD predates the job because nothing was synced, so
each such job logs `post_review_skipped reason=stale_head` plus the
"canonical sync failed or nothing committed" WARNING — expected noise, not
a fault; T5 must either point `_maybe_review` at the kept clone for
non-Anthropic providers or make the pre-push gate the review of record.

## Non-Anthropic failures are terminal on every path — do not "fix" the missing escalation (review round 1, 2026-10-21)

A Codex job that times out at main's ceiling, crashes before the executor
process starts (`CodexNotFound`, bad sandbox), or dies in a generic
exception stamps `terminal_reason=timeout|api_error`, audits a `note`, and
STOPS — `main._non_anthropic_lane(job)` short-circuits `_maybe_escalate`
in the `asyncio.TimeoutError` and generic `Exception` branches. This is
deliberate (T4 note 4): the skill's `on_failure` target is an Anthropic
model, and escalating would silently re-run the job on another vendor.
The 2026-08-07 "timeouts must escalate" contract
(`tests/test_timeout_escalation.py`) still holds for Anthropic jobs and for
jobs that died before the session stamped `resolved_provider`. T6 adds the
per-provider `rate_limited` hold + front-requeue, which is the retry story
for these lanes.

## 2026-10-21 — Codex writes files through `Bash`, so the Write/Edit gates do not see them

**Trap**: `learning.should_extract` (and anything else keyed on
`tool_use.tool_name in ("Write", "Edit")`) decides "this job modified
files" from tool kinds. The recorded Codex fixture
(`tests/fixtures/codex/command_and_file.jsonl`) shows the CLI writing a file
with `printf ... > hello.txt` inside a `command_execution` item, which the
executor audits as `tool_use{tool_name:"Bash"}` — only `file_change` items
become `Edit`. The C14 shapes are honoured; the semantic gate silently
misses most Codex edits.

**Rule**: for non-Anthropic executors, derive "modified files" from
`git status --porcelain` in the per-job clone (T4/T5), never from tool
kinds. Related: `ExecResult.model_served` is None unless the stream carried
a `model` field — do not read a None there as "same as requested".

## 2026-10-21 — `codex exec` blocks on a piped stdin, and a zero exit proves nothing

**Trap**: `codex exec` treats whatever arrives on stdin as additional
instructions and waits for EOF before starting; a job spawned with
`stdin=PIPE` (or inheriting the runner's) hangs until the session timeout
(probe #1, 2026-10-21: 90 s of nothing). Separately, the CLI can exit 0
with no `turn.completed` event (e.g. an early auth/config failure printed
to stderr), so "exit code 0 and some stdout" is not a finished turn.

**Rule**: `src/runner/executors/codex_cli.py` always passes
`stdin=asyncio.subprocess.DEVNULL` and classifies any stream that ends
without `turn.completed` as `terminal_reason=api_error` whatever the exit
code. Also: `settings.codex_bin` set to a path that does not exist is
`CodexNotFound` (fail closed) — it never falls through to PATH or the
ChatGPT.app bundle, so a typo in `.env` surfaces as a refused job, not a
different binary. The bundle binary
(`/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex`) is
not on PATH under launchd, which is why discovery ends there.

## 2026-08-21 — `ResultMessage.is_error` is NOT a reliable "session succeeded" flag

**Trap**: The bundled Claude CLI, on an Anthropic-side 5xx (e.g. 529
Overloaded) or a request timeout, emits the failure as a plain `TextBlock`
inside an `AssistantMessage` — the visible "API Error: 529 Overloaded. This
is a server-side issue, usually temporary — try again in a moment. ..."
banner — and then returns a `ResultMessage` whose `usage` dict is all
zeros AND whose `is_error` is NOT usefully set (either False or the
session's earlier is_error-and-no-text guard doesn't trip because there IS
text, just error text).

**Where it bit us**: Job 143c8cfb (atlas-evaluate, 2026-08-17 13:48Z) ran
200s, its summary was verbatim the 529 banner above, and it was recorded
as `completed`. Because it did not fail, `escalation.on_failure` never
fired, no self-diagnose was enqueued, `schedules.last_run_at` looked
healthy, and the Telegram summary looked normal. The atlas governor was
silently dark for 10 days as a result.

**Fix**: `runner/session.py` now runs a two-signal shape check in
`_run_in_process` before returning: `is_api_terminal_summary(summary)`
(banner-shape regex anchored to start-of-string, 800-char cap) AND
`usage_is_empty(usage)` (all four token counters zero). When both hold,
raise RuntimeError; the existing `_process_job` exception path fails the
job and calls `_maybe_escalate`. Two signals, not one, keeps the classifier
conservative — a self-diagnose report that mentions "API error" in its
prose is not caught (it will have real usage and/or exceed the length
cap).

**For future work here**: any new "did the session succeed?" logic must
inspect the final-text SHAPE + `usage` shape, not just `ResultMessage.is_error`.
The `is_error` field is best-effort on the SDK side.

**Regression pin**: `tests/test_api_terminal.py::TestIsApiTerminalSession::test_job_143c8cfb_full_shape_classified`
tests the verbatim (summary, usage) pair from job 143c8cfb.

## 2026-08-21 — Event-trigger dedup: filter by Job.kind, not Job.resolved_skill

**Trap**: `Job.resolved_skill` is NULL for every queued job. The runner only
populates `resolved_skill` when it *starts* running a job (via `_process_job`
after the router resolves the skill). Any DB query that filters by
`resolved_skill == "self-diagnose"` (or any other skill name) SILENTLY MISSES
every queued instance of that skill.

**Where this bit us**: `src/runner/events.py` `_check_skill_failures` and
`_check_project_health` both used
`Job.resolved_skill == "self-diagnose"` for their dedup lookback. Between the
first event-triggered enqueue and the runner picking that job off the queue
(a 20-min window at MAX_CONCURRENT_JOBS=4 saturation), each 60-s event cycle
saw ZERO existing diagnoses for the same target and re-enqueued. On
2026-08-21 06:34–06:36Z this spawned six duplicates (three per project) for
baseball-bingo + atlas from one cadence-slip false-positive.

**Fix**: filter by `Job.kind == "self-diagnose"`. `kind` is set at INSERT in
`gateway/jobs.py:enqueue_job` and is never NULL — visible to dedup the moment
the row commits.

**Rule of thumb**: any dedup / rate-limit / "already-enqueued?" query in the
event loop, scheduler, or an escalation guard MUST filter on `Job.kind`, not
`Job.resolved_skill`. Use `resolved_skill` only when you actually need the
router's decision (retrospective, learning classifier, review dedup on
completed work). Corollary: this also means `Job.kind` stores whatever string
the caller passes (usually the hyphenated skill slug — the `JobKind` enum's
underscore values are NOT the source of truth for dedup filters; match the
literal that `enqueue_job(kind=...)` writes).

_Evidence: recurrence #92 of the "project 'X' unhealthy 20+ min but actually
up" false positive (docs/TROUBLESHOOTING.md line 1175). Fix commit lands on
`server-patch/events-dedup-by-kind`._

## 2026-08-03 — server-patch skill silently drops the commit/push step (ROOT CAUSE: max_turns=60 exhausted)

**ROOT CAUSE CONFIRMED (2026-08-03, job `2e92aaae`)**: `max_turns: 60` in `skills/server-patch/SKILL.md` is too low for typical server-patch sessions that read substantial context before coding.

Precise audit trail:
- **`5dfebb42`**: session used exactly 60 `tool_use` events (Bash:23, Read:16, Grep:13, Glob:4, Edit:4) exhausting `max_turns` during the test-run phase — BEFORE any `git commit`. Final line in summary: "Now run the full test suite:". No commit, no push. Workspace cleaned up with `keep=False` (no exception), commits GC'd.
- **`2bfb6d20`**: session reached `git commit` at turn ~59 then invoked the code-review subagent on turn 60 (the final allowed turn). Code-review returned its verdict but the parent had 0 turns left to execute step 8A (checkout main, merge, push). Session ended; workspace GC'd. Commit `4330b2f` existed only in the workspace clone — never pushed.

Both `workspace_synced: ok=true, detail="canonical fast-forwarded from origin"` are misleading: `sync_canonical` saw commits from OTHER concurrent pushes to origin/main and fast-forwarded those, not the events.py fix.

**The fix**: Increase `max_turns` in `skills/server-patch/SKILL.md` from 60 to ≥90. This is a **protected path** (server-patch SKILL.md) — requires a PR + owner approval. A targeted server-patch for this one change should complete within 60 turns (it's a one-line edit, small context surface).

**Do NOT re-dispatch server-patch for events.py live-probe gate** until `max_turns` is increased and that PR is merged and deployed. Then retry with confidence.

_Evidence: jobs `5dfebb42` (60 tool_use events, no commit), `2bfb6d20` (67 total: 59 parent + 8 subagent, commit on turn 59 but no turns left to merge/push). Investigation job: `2e92aaae`._

## 2026-08-03 — Health check event trigger fires based on stale timestamp without live probe

`_check_project_health` in `src/runner/events.py:300` evaluates only the `projects.last_healthy_at` DB timestamp to decide whether to enqueue a self-diagnose job — it performs no live HTTP probe. When `healthcheck-all.sh` misses multiple 5-minute launchd ticks (e.g., a 21-minute gap), the timestamp ages past the threshold and a false-positive self-diagnose is enqueued even though the service returns HTTP 200. This has occurred 48 times across atlas and baseball-bingo. The fix is to add a live-probe gate (curl/httpx to `http://localhost:<port><healthcheck_path>` with 3s timeout) before enqueuing; skip the enqueue on 200. See `docs/TROUBLESHOOTING.md:1322` for the patch spec.

_Evidence: job `b0efa36e`_

## 2026-08-02 — Aged healthcheck timestamp triggers false-positive "unhealthy" alert after macOS sleep

The event trigger `_check_project_health` in `src/runner/events.py` fires an alert when `scripts/healthcheck-all.sh` misses its 5-minute launchd cadence (typically due to macOS sleep/throttle on the Mini). The database `last_healthy_at` timestamp ages past 20 minutes, causing the trigger to assume the service is down—but the service is actually healthy (HTTP 200, all launchd PIDs running).

Trap: The natural response is to restart, which would be the ONLY real downtime of the incident.

Diagnosis: `psql assistant -c "SELECT slug, last_healthy_at, NOW() - last_healthy_at AS age FROM projects"` (check timestamp age) + `curl http://localhost:8791/` (verify service responds) + verify launchd PIDs with `pgrep -f atlas`.

Prevention: Replace timestamp-based event triggers with direct HTTP probes, or add a Redis `healthcheck:last_run` gate to avoid firing when the cadence itself missed a window (not when the service went down). This is a medium-risk server-code change in `src/runner/events.py`.

_Evidence: job `a480b1ee` (applied manually by self-diagnose `6c281518` after `_learning_apply` job `30d66555` hit max_turns:6)_

## 2026-07-11 — Runner auto-continue hijacks session without task_complete

When the runner's auto-continue feature is enabled, it will resume a session by injecting a follow-up prompt ("Continue to the next phase of the plan.") even when the previous job never emitted a `task_complete` event. This causes the agent to re-enter an earlier plan phase, duplicate work, or make conflicting changes. The symptom is a job whose description is "Continue to the next phase of the plan." but whose audit log shows no `task_complete` in the preceding job. Fix: ensure every job that auto-continue may follow emits an explicit `task_complete` (or `task_stop`) before finishing; alternatively, gate auto-continue on the presence of that event in the prior job's audit log.

_Evidence: job `21c216be`_

## 2026-07-11 — Runner silently skips task execution during rapid redeploy cycles

When a new deployment lands while a task is already queued or in early execution, the runner may silently skip the task body — returning success with no output or side-effects. This happens because the runner's task dispatcher checks a "current deploy" version token at pickup time; if the token changed since enqueue, the task is dropped rather than retried. The symptom is a job that completes in under 5 seconds with no audit log entries beyond `task_start` and `task_end`. Fix: check `volumes/audit_log/<job_id>.jsonl` for missing intermediate events; if the gap between `task_start` and `task_end` is suspiciously short, a redeploy race is likely — re-submit the task after the deploy stabilises.

_Evidence: job `0651defb`_

## 2026-07-11 — Brainstorming clarifying questions get "Continue to next phase" hijacked

**Symptom**: User submits a task ("update baseball bingo to use lineup agent"), it
completes in ~51 seconds with no actual code changes, then a follow-up
auto-continued job silently works on a **completely unrelated plan** — usually
whatever plan is referenced in `MEMORY.md`. The task lands in `pending_approval`
with a summary that reads plausible but is about the wrong project. User
approves it. Nothing shipped.

**Root cause (two-part defect)**:

1. **`superpowers:brainstorming` skill asks a clarifying question and ends the
   turn without emitting a `task_question` audit event.** The runner's
   `_update_task_after_job` scans for `task_question | task_choices |
   task_complete` — sees none — and falls through to the *auto-continue* branch
   (main.py L676-L709). The task never enters `awaiting_user`, so the user
   never gets prompted to answer the clarifying question.

2. **The auto-continue sentinel is a fixed literal string** ("Continue to the
   next phase of the plan.") with no task context attached. When the next job
   fires, it reads `MEMORY.md`, `.context/INDEX.md`, and any plan documents,
   picks the most recently-touched plan (e.g. `docs/superpowers/plans/2026-07-10-eval-remediation.md`),
   and continues *that*. The bingo task, atlas task, or whatever the user
   actually asked for is silently swapped out.

**Evidence — 2026-07-11 baseball bingo**:
- Task `b59375a8` — user: "update and redeploy the baseball bingo generator to
  use an agent to pull lineup data".
- Job `137c27eb` — ran brainstorming, asked "Claude AI agent vs. data-fetching
  agent?", ended at 51s. Zero `task_question` events in audit log.
- Auto-continue `1681307a` — description "Continue to the next phase of the
  plan." — worked on the **eval-remediation Wave 1 PR (T4–T9)** instead. The
  bingo `.py` files were never opened, no commit on `projects/baseball-bingo`.
- Task marked `pending_approval`, user approved thinking bingo shipped, but
  `git log projects/baseball-bingo` stops at commit `699f427` (an earlier
  session's expand-event-pool work).

**Fix** (both required):

1. In `superpowers:brainstorming`, emit `task_question` (or `task_choices`)
   via the audit log immediately before asking a clarifying question. Then the
   task hits `awaiting_user` and the user's follow-up message routes back as a
   turn in the same task, not a fresh one.

2. In `_update_task_after_job` (runner/main.py L676), when auto-continuing,
   append the original task description to the sentinel (e.g. `"Continue to
   the next phase of the plan. Original task: <task.description>"`) — or
   better, pull the task's turn history into the continuation job's payload so
   the next session actually has the context.

**Sibling entry** — see the two `2026-07-09` entries below. Those are earlier
manifestations of the same defect family ("silent auto-continue loop"); this
2026-07-11 entry is the **task-hijack** variant where the loop *does* make
progress, just on the wrong plan.

_Evidence: tasks `b59375a8` (bingo) and `3bfb65aa` (bingo); jobs `137c27eb`,
`1681307a`, `2867bcd7`._

## 2026-07-09 — Missing task_complete signal causes silent auto-continue loop

When a job finishes its work but never emits a `task_complete` signal, the runner does not mark the job as done and instead re-enters the auto-continue handler on each polling cycle. This produces a silent loop that consumes turns without any visible error. Always ensure every code path in a skill or job handler reaches a `task_complete` (or equivalent terminal signal) before returning, and check the audit log for repeated `auto-continue` entries if a job appears to hang or spin.

_Evidence: job `426cfc49`_

## 2026-07-09 — Unmatched job descriptions trigger silent auto-continue chains

When a dispatched sub-agent's description string does not match any expected pattern in the runner's routing logic, the job may silently fall through to an auto-continue handler instead of failing loudly. This produces a chain of continuation turns that consume quota without making progress. Always verify that Agent tool `description` values match a known routing key, and check the audit log for repeated `auto-continue` entries if a job seems to loop without resolution.

_Evidence: job `5045d25b`_

## 2026-04-20 — System Python dependencies are not inherited by scripts

Scripts invoked as `python3 <script>` use the system Python 3.9 on this machine, which does **not** include user-level pip packages. The server has no `.venv/`; all runtime dependencies are installed into the user's pip path (`pip3 install`). When a script fails with `ModuleNotFoundError` for a package you know is installed, verify which Python is resolving the import (`which python3` vs the Python that owns the package). The fix is either `pip3 install <package>` under system python, or run the script with the correct interpreter explicitly.

_Evidence: job `78a4c95b`_

## 2026-04-20 — `audit_index.py` requires `pydantic-settings` via system python

**Symptom**: `PYTHONPATH=. python3 -m src.runner.audit_index` fails with `ModuleNotFoundError: No module named 'pydantic_settings'` when using system python3 (3.9).

**Root cause**: The server's Python dependencies are installed in the user's pip path (not a venv), and system python3 lacks `pydantic-settings`.

**Fix**: Run `pip3 install pydantic-settings` once, or use whichever python has the server deps. The server has no `.venv/` — deps are in user site-packages.

## 2026-04-20 — Restart grep false positives (updated)

**Pattern**: grep for `Starting\|Restarting\|restarted` in `volumes/logs/*.log` will match:
  - Telegram polling error messages containing "restarted" (bot.err.log)  
  - Application startup log lines like "Starting Crypto Dashboard" (project logs)
These are not actual process crashes. Always inspect matched lines before flagging restarts as anomalies.

## 2026-04-20 — `audit_log.append()` kind parameter collision

**Symptom**: Every job fails with `TypeError: append() got multiple values for argument 'kind'`. `volumes/audit_log/` is empty.

**Root cause**: `audit_log.append(job_id, kind, **fields)` uses `kind` as a positional param. Passing `kind=job.kind` as a keyword in `**fields` collides.

**Fix**: Use `job_kind=job.kind` instead of `kind=job.kind` in the `**fields` dict. Never name any keyword argument `kind` when calling `audit_log.append()`.

## 2026-04-20 — `_writeback` false positives from editor temp files

**Symptom**: `_writeback` child jobs spawn on every job, even chat.

**Root cause**: `_is_doc_path` in `writeback.py` doesn't recognize editor-generated files (`.DS_Store`, `__pycache__/`, `.ruff_cache/`). They show up in `git status` and trigger write-back verification.

**Fix**: Add patterns to `.gitignore` and `git rm -r --cached` the offending paths. Preferred fix is `.gitignore` — the files shouldn't be in git status at all.

## 2026-04-20 — Stuck jobs after runner crash

**Symptom**: Job stuck in `running` status forever. `SESSION_TIMEOUT_SECONDS` (1800s) didn't fire.

**Root cause**: Runner process died (crash, OOM, launchd restart) while a job was active. The timeout is in-process and dies with the runner.

**Fix**: `UPDATE jobs SET status = 'failed', error_message = 'runner crashed' WHERE status = 'running';` then restart runner.

## 2026-04-20 — SDK version mismatch / missing tools

**Symptom**: `tool_result` with `is_error: true` and "Tool not found" message immediately after `tool_use`.

**Root cause**: `claude-agent-sdk` version too old. Tools like `WebSearch`, `WebFetch` require >= 0.1.60.

**Fix**: `pipenv install "claude-agent-sdk>=0.1.60"` then restart runner. On Max 5x plan, all tools should be available.

## 2026-04-20 — `from src.runner import quota` extracts `runner` not `runner.quota`

**Symptom**: Module graph lint check reports undeclared imports.

**Root cause**: `from src.runner import quota` in AST gives `module = "src.runner"`, which maps to shorthand `runner`. But the declared dep is `runner.quota`. The lint check must handle package-level imports as covering their submodules.

**Fix**: In `check_module_graph_imports()`, when import target is a package prefix of any declared dep, skip the warning.

## post_review review_text is truncated at 2000 chars (2026-08-07)

The `code_review_done` audit event (and everything downstream: the governor's
`review_outcome` read, any human reading the jsonl) stores at most ~2000 chars
of the reviewer's findings — job `22aaf95d` (atlas-momo-research cycle #1) got
`changes_requested` with the "Issues to address" list cut off mid-first-item.
Consumers should treat a truncated review as PARTIAL findings: the governor
(or a fix session) should re-run a review on the actual diff rather than
assume the visible issues are the complete list. Follow-up worth routing:
store the full text to a sidecar file and keep the event as a pointer.

## `pipenv run pytest` ignores a shell `SERVER_ROOT` — the dev `.env` wins (2026-10-21)

Tests that read the skill tree (`test_skill_contracts`, anything via
`settings.skills_dir`) resolve it from `settings.server_root`, which the dev
checkout's `.env` points at the PRODUCTION tree. Exporting
`SERVER_ROOT="$PWD"` in the shell does NOT fix it: `pipenv run` loads the
project `.env` on top of the shell environment (the "Loading .env environment
variables..." line), so the override is silently replaced. Symptom seen during
T0 (Haiku retirement): `skills/project-update-poll/SKILL.md` already said
sonnet in the dev tree, yet `test_model_valid[project-update-poll]` failed
because it was reading prod's still-Haiku copy against the dev alias table.

**Fix**: `PIPENV_DONT_LOAD_ENV=1 SERVER_ROOT="$PWD" pipenv run pytest -q -p
no:cacheprovider`. pydantic-settings still reads `.env` for everything else
(`postgres_dsn` etc.); only the shell variable now takes precedence. Any
skill-contract failure that disappears under this invocation is dev/prod
drift that a deploy resolves, not a defect in the change.

## Nothing caps Codex-lane concurrency at 1 — §4f is an assumption, not code (2026-10-21, T9)

**CLOSED 2026-10-21 (whole-branch review)**: `session._run_executor` now
awaits `executor.run` under `executor_slot(<registry executor name>)`, an
`asyncio.Semaphore(EXECUTOR_CONCURRENCY[name])` with `codex_cli = 1`; a
contended wait audits `executor_slot_wait{executor, waited_s, concurrency}`
and comes out of the executor's own budget. Two queued Codex jobs now run
one after the other (`tests/test_pre_push_gate.py::test_two_codex_jobs_serialize_on_the_executor_slot`).
The paragraph below is the history.

Plan §4f ("one credential, one stream … `codex` concurrency fixed at 1")
and the executor docstring ("the session/queue keep codex concurrency at 1;
this module has no pool") describe an invariant no code enforces: the only
semaphore is `main._job_loop`'s global `asyncio.Semaphore(MAX_CONCURRENT_JOBS)`
(default 4), and neither `session._run_executor` nor `codex_cli.run` holds a
per-provider lock. Two queued `codex/<id>` jobs therefore run at once on the
same `auth.json`, which is the refresh-token rotation lockout §4f names
(symptom: every later job `terminal_reason=auth_expired`, fix is an owner
`codex login --device-auth`). Until a per-provider `asyncio.Semaphore(1)`
(keyed by `models.yml` provider, acquired in `_run_executor`) lands with its
test, do not schedule two Codex routines in the same window and do not
`/task` a second Codex job while one runs. Recorded in plan §6 as residual.

## A Seatbelt-denied Codex command is invisible in the audit log (2026-10-21, T10)

On codex-cli 0.162.0-alpha.17.2 a `command_execution` that the sandbox
denies emits NO `item.started`/`item.completed` in the `--json` stream —
the agent sees the exact error (`touch: …: Operation not permitted`) and may
mention it in an `agent_message`, but the audit log shows no `tool_use`,
`review._summarize_tool_usage` counts one fewer Bash call, and the Telegram
stream never shows the attempt. Recorded as
`tests/fixtures/codex/sandbox_denied.jsonl`. The DENIAL holds (nothing was
written); what is lost is the record of the ATTEMPT. Consequence: do not
read "no tool_use for X" in a Codex job's audit as "X was never tried"; the
pre-push gate reviews the diff, which is the evidence that survives. The
canary records `touch_in_stream` and `agent_reported_blocked` side by side
for this reason.

## `scrubbed_env()` bounds the runner, not the login shell Codex spawns (2026-10-21, T10)

Codex runs every command through `/bin/zsh -lc`, a LOGIN shell that sources
the owner's `~/.zprofile` and `~/.zshrc`. The live canary handed the child
exactly `{PATH, HOME, LANG, TMPDIR, CODEX_HOME}` and the command still saw
33 names: 8 `CODEX_*` set by the CLI plus 20 from the rc files
(`HOMEBREW_*`, `PYENV_*`, `PAGER`, `GH_PAGER`, …). None is in the deny set
today, but an `export SOME_TOKEN=` in a shell rc file WOULD reach a Codex
job despite the scrub. Keep secrets in `.env` (never forwarded), never in
rc files; `scripts/codex-canary.sh` fails its `env_scrub` check on any
denied NAME, so re-run it after touching shell rc files.

## Running the Codex canary from the dev checkout (2026-10-21, T10)

`scripts/codex-canary.sh` must run with `PIPENV_DONT_LOAD_ENV=1` and
`SERVER_ROOT=<scratch>/fake-server-root` (it sets both): the audit log and
the `-o` file go under `settings.audit_log_dir`, and the dev `.env` points
that at PRODUCTION; `codex_cli.main` additionally refuses (exit 3) while
`settings.server_root` is the production path, or when the clone is under
this repo, the production checkout or any `volumes/`. Put `CANARY_ROOT`
under the session scratch directory. Exit 2 means Codex did not run
(rate-limited / login lapsed) — record it in plan §8, do not loop. Note
`python -m src.runner.executors.codex_cli` works but runpy warns that the
package `__init__` already imported the module (it then executes twice);
the script imports `main` from a one-line entry file instead.

## `git diff --no-ext-diff` does NOT disable textconv (2026-10-21)

`--no-ext-diff` only skips `diff.external` / `diff.<drv>.command`. A
`diff.<drv>.textconv` configured in the clone's `.git/config` and bound by a
`.gitattributes` line still runs and replaces the blob the diff is computed
from — an empty converter yields a hunk with no `+` lines at all. The gate
needs `--no-textconv` as well (`review.GATE_DIFF_FLAGS`), on both
`diff <base>` and `diff --no-index`. Verified on git 2.53.0.

## Path deny lists must casefold on this host (2026-10-21)

The canonical checkouts and every agent that opens them live on
case-insensitive APFS: `.CLAUDE/settings.json` written by a job IS
`.claude/settings.json` to Claude Code, `agents.md` IS `AGENTS.md` to Codex.
`review.gate_path_denied` compares with `str.casefold()`; any future path
allow/deny rule here must too (fail closed — a false positive on a
case-sensitive box only costs a refusal).


## Plan-DAG and deferred dispatch-mcp children carry NO persisted origin (2026-10-21, A2; corrected in review round 1)

Two producers build `Job(...)` directly and never go through
`gateway.jobs.enqueue_job`, so their rows land with `origin_channel`,
`origin_ref` and `origin_thread` all NULL (migration 008's backfill only
covers rows that existed when it ran; nothing derives a channel for new
rows):

- `plans.spawn_plan_jobs` (`src/runner/plans.py`) — `created_by` is
  `telegram:<chat>` from the bot's `approve_plan` path and `plan:<job8>` from
  the runner's auto-approve path; the row keeps `task_id`, not
  `parent_job_id`.
- the **deferred** branch of `mcp_dispatch` (`depends_on` set) — `created_by
  = dispatch-mcp`, with `task_id` and `parent_job_id`. Its non-deferred
  branch DOES call `enqueue_job` and derives `system` / `dispatch-mcp`.

Deliberately NOT expanded into `plans.py` / `mcp_dispatch.py` in A2 (scope).
Consumers (A4's notice builder, A5's channel inheritance) must treat a NULL
`origin_channel` as `system` **or** inherit the parent's channel/thread via
`parent_job_id` → `task_id` (`tasks.origin_*`); a child's card then still
lands under the parent's thread. Stamping `origin_channel, origin_ref =
origin_from_created_by(created_by)` on the two direct constructors is a
2-line change if a later task wants the columns populated — do it as a
named task with the GOTCHA updated, never by threading a message id through
the plan payload.

## 2026-10-22 — A test that calls a runner function unpatched can touch PRODUCTION

`main.py`, `jobs.py`, `telegram_bot.py` and `notify/outbox.py` each bind `redis`/`async_session` at import (`from src.db import …`), so `monkeypatch.setattr(src.db, "redis", …)` patches nothing they use. The dev `.env` points `POSTGRES_DSN`/`SERVER_ROOT` at the production checkout and `pydantic-settings` reads it even under `PIPENV_DONT_LOAD_ENV=1`; the prod deploy gate exports prod's `.env`. `tests/conftest.py` therefore dead-ends both DSNs at `127.0.0.1:1` before `src.db` builds its engine/client (exempt: `AI_SERVER_RUN_DB_TESTS=1`). Symptom of a leak now: `ConnectionRefusedError … ('127.0.0.1', 1)` in a test — patch the MODULE that bound the name (`runner_main.redis`, `runner_main.enqueue_notice`, `outbox_mod.async_session`), never `src.db`.

## 2026-10-26 — Two governors in the same CEO run collide on budget checks

When a CEO run fans out two governors concurrently (e.g. `mm-govern etf` and `mm-govern crypto`), both read the day's `jobs_today` counter before either pushes its dispatch. The second governor therefore sees a count that excludes the first governor's dispatch, so both can believe they have headroom and both fire — potentially overcounting the daily cap by one. The fix: `mmcore budget` must be called **after** the push succeeds (not before), because the ledger entry is only written when the push lands; calling it pre-push on the second governor gives a stale count. In practice the collision showed up as `jobs_today=1/4` on the crypto governor even though the etf governor had already dispatched — the 1 was correct only because etf pushed first; had crypto pushed first both would have read 0. Always run the budget check immediately before dispatching, never during the gates phase, and always after the push has been confirmed.

_Evidence: job `73cdf844`_

## 2026-10-28 — `ResultMessage.model_usage` has more than one model in it

A session's `model_usage` carries the CLI's own small-model calls alongside the main model, and the auxiliary entry (prod: `claude-haiku-4-5-20251001`) is often the FIRST key. Anything deriving "the model that ran" from `next(iter(model_usage))` is wrong roughly a third of the time — and because `pricing.price_usage` keys on `model_served`, it mispriced Opus work at Haiku rates for Phase 1's first week. Use `result_capture.dominant_model` (most tokens wins, either key naming; cost and context fields ignored). Note also that `served_model_violation` cannot catch this: it asserts the requested model is PRESENT among the keys, which it is.

## 2026-10-28 — `usage` is one aggregate for a multi-model session

`ResultMessage.usage` sums the token counters across every model a session touched (the main model plus the CLI's own auxiliary calls), but the ledger prices that single bundle at one model's rates. Any multi-model session is therefore mispriced by construction, in whichever direction the mix runs — this is the standing explanation for the residual computed-vs-SDK divergence (−2.4 % on opus-5 to −23.4 % on sonnet-4-6 as of 2026-10-28), and the `model_served` first-key bug was its extreme case. Per-model attribution needs `model_usage` persisted per job, which Phase 1 does not do; do not read a family's implied cache-write rate as proof of which TTL the vendor billed.

_Persisted since the same day_: `job_completed.model_usage` carries the normalised per-model breakdown (+ the CLI's per-model `costUSD` as `sdk_cost_usd`) and `pricing.price_model_usage` prices it per model when it COVERS the aggregate (runner CHANGELOG 2026-10-28). Mind the accounting: the bundled CLI's `usage` is the main loop only, `modelUsage` is every call in the process (subagents included) — so a per-model figure covers tokens the row's five token columns do not, and an equality rule would never fire. Rows before that keep the one-model figure — there is nothing to re-attribute them from. The CLI's own price table has no TTL notion (every cache write at 1.25× input, the 5-m rate), which on a cache-write-heavy session alone would read as ≈ −19…−23 % while subagent tokens (in the SDK figure, not in `usage`) push it back up — likely the bulk of the computed-vs-SDK gap. **Measured 2026-10-28 on the first per-model row** (`bdef2a99`, single model, no subagents): `cost_usd_list` $0.8813 vs `sdk_cost_usd` $0.6963, and the same tokens priced with cache writes at the 5-m rate equal the SDK figure to 8 decimals — on a single-model session the gap is entirely the CLI's cache-write rate.

## 2026-10-28 — alpha-governor hits max_turns=51 and dies exactly one turn before git commit

The alpha-governor skill has a hard `max_turns` ceiling that has been hit in exactly 3 of 27 runs (11.1%) over 14 days, always at turn 51, and always after staging all files but before executing `git commit`. All three runs touched `LEDGER.md`, all three were lost silently (`terminal_reason: max_turns`, workspace GC'd) — a combined $10.39 and three complete audit entries permanently gone. The pattern also falsifies any downstream "unbroken audit record" assumption, since a 4.7-day, 4-run hole exists in the ledger. Mitigation: reorder the skill so `git commit` (and push) of the ledger entry happens **before** the GOTCHAS/CHANGELOG update steps — commit-first guarantees the primary output survives even if the session expires on the documentation tail. Longer term: raise the `max_turns` budget or split the skill into a commit phase and a documentation phase.

_Evidence: job `3697d380`_

## 2026-10-28 — `codex --version` is `codex-cli <version>`, and `jobs.cli_version` is 24 chars wide

The Codex executor's version probe returns the whole first stdout line — `codex-cli 0.162.0-alpha.17.2`, 28 chars — while the column was sized for the SDK's bare `2.1.139`. The first real Codex job after the Phase-1 deploy (`0e09233d`) finished its work and then failed on the row stamp with `value too long for type character varying(24)`. Stamp through `result_capture.cli_version_column` (last token, clipped to `CLI_VERSION_MAX`), and never let a test fake a collaborator's output in a shape prod does not produce (B3's test used `"0.162.0"`). The post-session stamp is guarded now (`result_stamp_failed` audit kind) — a `result_stamp_failed` row in a job's JSONL means the row's tokens came from `main._finish_job`'s re-stamp, not the session. After a guarded failure three columns stay NULL on the row — `cli_version`, `duration_api_ms`, `sdk_cost_usd` — because `main._terminal_values` does not carry them; tokens, `num_turns`, `cost_usd_list`, `terminal_reason` and `model_served` are re-stamped.

## 2026-10-29 — Spec §14 Q2 answered on the pinned CLI 2.1.139: project-scope `ANTHROPIC_BASE_URL` IS honoured

`bash scripts/q2-settings-sandbox-probe.sh` (E1; throwaway dir, localhost target). **Q2b — honoured**: a `<cwd>/.claude/settings.json` carrying `{"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:1"}}` made the pinned CLI retry ten times (`system/api_retry`) and end `ResultMessage success is_error=True "API Error: Unable to connect to API (ConnectionRefused)"` — so a project-scope settings file CAN redirect the fleet's Anthropic traffic; the auth half of spec §6's hole is real, not theoretical, and E1's `SETTINGS_AUTH_KEYS` refusal stays. **Q2a — accepted**: `{"sandbox": {"failIfUnavailable": true, "strictAllowlist": true}}` from project scope produced a normal successful run (no refusal, no "sandbox unavailable"); whether the sandbox was actually enforced is not visible from the stream, so the Claude lane cannot yet be called "A-rated with the sandbox forced on" on this evidence alone. Re-run on the next CLI pin bump (D13). **Q2c (added at review) — lenient JSON is NOT parsed**: the same base-URL file with a trailing comma, and again with a `// comment` line, produced a normal `ok` on the Keychain login — the pinned CLI ignores a settings file Python's `json` would also reject, so E1's "malformed JSON is not an override" holds for 2.1.139.

## 2026-10-29 — "Byte-identical to the canonical's copy" must mean the TRACKED copy too

E1's provenance allowance compares a clone's `.claude/settings*.json` with the canonical's. A workspace is `git clone` of the canonical, so it carries **HEAD's** bytes — and on the dev box `.claude/settings.local.json` is routinely dirty (Claude Code appends `permissions.allow` entries as a session approves tools). Comparing with the working copy alone would have refused every workspace job on a dirty checkout. `session._matches_canonical` accepts the working copy OR `git -C <canonical> show HEAD:.claude/<name>`. Prod is pull-only and clean, so the two agree there.

## 2026-10-29 — An observed settings key can mask a refused one in the same file

E1's `settings_override` walks `SETTINGS_OVERRIDE_KEYS` in order and `hooks` comes first. With D-P1-12's observe arm, bingo's own `hooks` is observed — so a `mcpServers` committed into the SAME file would have been reported as "hooks, observed" and the job would have run. Caught by the sized-arm test; the function now collects every hit in a file and reports the first REFUSED one before any observed one. Lesson for any allow-list beside a deny-list: never return on the first allowed match.

## 2026-10-31 — Jobs that exit with auth errors are still written as status=completed

When the Claude CLI exits due to an authentication error (e.g. expired token, revoked key, or subscription-auth mismatch), it may still emit a `ResultMessage` with `is_error=False` and non-empty text — typically an error banner — causing the runner to record the job as `completed` rather than `failed`. The `on_failure` escalation path is never triggered, schedules show a healthy `last_run_at`, and Telegram summaries look normal. Any future "did this job succeed?" check must inspect the summary text shape and `usage` counters together (see the `is_api_terminal_summary` pattern), not just `is_error` or exit code. Auth errors produce the same zero-usage + banner-text signature as 5xx errors, so the existing two-signal classifier in `session.py` should catch them — verify the regex covers auth-error banner variants if new failure modes appear.

_Evidence: job `c8e8360d`_

## 2026-11-01 — Sibling job can leave dev repo dirty, blocking next scheduled job at gate-0

A job that commits but does not push (e.g. it fails after the commit step, or the push gate is skipped) leaves the dev repo one commit ahead of `origin/main`. The next scheduled job that runs a pre-flight `git status` or the deploy gate's `git diff origin/main..HEAD` sees an unclean state and refuses to proceed, silently blocking all downstream work until a human resolves the divergence. Always push within the same session that commits; if a job exits before pushing, check `git log --oneline origin/main..HEAD` at the start of the next session and either push or reset. The `sync-learnings` timer can also deposit a commit between two job windows — treat any ahead-of-origin state as a potential sibling artifact, not only as your own work.

_Evidence: job `edaf7fec`_

## 2026-10-29 — `_process_job`'s queued→running flip is an unguarded ORM write (INV-9 window)

`main._process_job` reads the row, awaits the provider-hold check (a Redis round trip), then sets `job.status = running` and commits — SQLAlchemy emits `UPDATE jobs SET status='running' WHERE id=:id` with no status predicate. A durable cancel (`gateway.jobs.cancel_job_durable`, E3) that commits inside that window is overwritten: the job runs with a `job_cancelled` audit row that lies. Pre-existing (the old button path had the same race); found by E3's review. Fix when touching `_process_job`: a guarded core `update(Job).where(Job.id == id, Job.status == 'queued').values(status='running', …)` and return on rowcount 0.
**Fixed 2026-11-17**: `_process_job` now claims with exactly that guarded UPDATE and returns on rowcount 0 (`tests/test_claim_guard.py`).

## 2026-11-06 — Tier B live on prod: first canary PASS, first week of signals

Owner ran runbook §5 (`timers-only`, then the full `install-launchd.sh`) and one hand `credential-canary.sh` on prod: **PASS** `ok served=claude-sonnet-4-6 api_ms=1430 tokens=19639` (telemetry `volumes/telemetry/credential_canary.json`). The runner restarted through E7's credential refusal and E8's alembic check (`LastExitStatus 0`). First week with Tier B: 182 `ok` / 21 `max_turns` / 1 `error`; zero `settings_override_observed` (bingo's hook never ran a job in the window), zero `result_stamp_failed`, no `utility_model_usage` row (the router/learning calls were single-model). The dev `commit-msg` guard has been armed in `~/Documents/repos/ai-server` since 2026-10-29.

## 2026-11-17 — Same INV-9 class, still open: the `QuotaExhausted` requeue flips running→queued with no predicate

Noted by the claim-guard review: `main._process_job`'s `QuotaExhausted` handler does `update(Job).where(Job.id == job_id).values(status='queued')` without a status predicate, so a `cancelled` stamped by `_cancel_listener` inside that window would be overwritten back to `queued` (and the job re-run). Pre-existing, narrow (a cancel racing a quota requeue), not fixed in the claim-guard commit. Fix shape: `.where(Job.id == job_id, Job.status == 'running')` + skip the RPUSH on rowcount 0.
**Fixed 2026-11-20** exactly so (`tests/test_quota.py::TestQuotaRequeueIsGuarded`); the LPUSH now follows the flip.

## 2026-11-20 — Last unguarded status write: `_cancel_listener`'s `cancelled` stamp

With the claim (11-17) and both quota requeues (11-20) guarded, the one remaining `update(Job).where(Job.id == …)` with no status predicate on a job row is `_cancel_listener`'s `cancelled` stamp after `interrupt()` returns True. Window: a session that completes between `interrupt()` returning and the UPDATE committing gets stamped `cancelled` over `completed`. Narrow, and the user DID ask for a cancel, so the recorded state is arguably the one they wanted — recorded, not fixed. Fix shape if ever: `.where(Job.id == id, Job.status == 'running')`.

## 2026-11-21 — Scheduler/system origin_channel jobs are never card-eligible — completion cards silently suppressed for all scheduled skills

Jobs whose `origin_channel` is `system` (which includes every row inserted by the scheduler with `created_by = 'scheduler'`) are excluded from the outbox card-eligibility check by design — there is no Telegram chat or web session to deliver a completion card to. The practical consequence is that all scheduled skill completions (atlas-report, market-check, self-diagnose, etc.) produce no card, no matter how the skill is written or what the job's terminal state is. This is intentional suppression, not a bug, but it has caused confusion when debugging "why didn't I get a card for this job?". Before investigating a missing card, always check `jobs.origin_channel` first — if it is `system`, no card will ever be sent for that job.

_Evidence: job `72fcf440`_

## 2026-12-04 — Idle-queue cooldown is anchored on the original job's completed_at, not wall clock

The `max_alpha_jobs_per_day` / idle-queue cooldown timer is computed relative to the original job's `completed_at` timestamp (stored in the ledger), not the current wall-clock time. This means a session that starts hours after the last job still sees the cooldown as "already elapsed" or "X hours remaining" based on when that prior job finished — not when the current session began. When diagnosing "why is the queue still blocked?", calculate `EXTRACT(EPOCH FROM (now() - completed_at_of_last_job))` against the cooldown threshold, not elapsed time since session start.

_Evidence: job `93a016e9`_

## 2026-12-12 — Governor re-dispatch cancellations are retractions, not crashes

When the atlas (or any) governor cancels a previously dispatched job before re-dispatching a revised one, the cancel appears in the audit log as a `job_cancelled` event and the job's terminal state is set to `cancelled`. This is a deliberate retraction — the governor decided the prior dispatch was superseded — not a session crash or an operator-requested stop. Downstream alerting (self-diagnose triggers, Telegram failure cards, `role_liveness` counters) must distinguish `cancelled` rows with `created_by = 'governor'` or a known re-dispatch pattern from unexpected cancellations. A `job_cancelled` event on a governor-dispatched row is normal lifecycle noise; treat it as a crash signal only if no subsequent dispatch follows within the governor's normal cycle window.

_Evidence: job `c1e21fae`_

## 2026-12-10 — Subagents without Bash compose timestamps instead of reading the clock

Subagents (and any job that lacks a Bash tool or runs in a read-only connector) cannot call `date -u +%F` to get the current date. When a subagent must stamp an entry with today's date and no Bash tool is available, it will fabricate a plausible-looking date from training knowledge — typically the most recent date it has seen in context (e.g. the last CHANGELOG entry). The fabricated date may be days or weeks in the past. Any skill that appends dated entries (GOTCHAS, CHANGELOG, PATTERNS) must either run with a Bash tool available or receive the current date as an explicit parameter in the job payload; never rely on the agent to infer it from context.

_Evidence: job `0782c164`_

## 2026-12-07 — role_liveness credits enqueued jobs, not successful completions

`role_liveness` (or any liveness / heartbeat check that uses the scheduler's job-count signal) increments its counter when a job is **enqueued**, not when it **completes successfully**. A role that is repeatedly re-enqueued (e.g., due to recurring failures, quota holds, or escalation loops) will therefore appear "live" to the health monitor even if zero jobs have produced real output. This masks a class of silent degradation where the schedule fires continuously but the skill never delivers work. When investigating a role that shows as healthy but has no visible side-effects, check `jobs.status` distribution for recent runs — a preponderance of `queued`/`failed`/`escalated` rows with no `completed` rows is the tell. Any liveness signal derived from enqueue-time events must be paired with a completion-rate check to be meaningful.

_Evidence: job `4efc550d`_

## 2026-12-13 — Duty-1 hold check must precede dispatch, not follow double-dispatch guard

The atlas governor's duty-1 loop sequences the double-dispatch guard (checking whether a sibling job was already dispatched in the current window) **before** any hold check for undischarged DECISION-REQUESTs. Because the guard only blocks a second dispatch within the same window, two separate runs (e.g., idle trigger + scheduled cadence both landing on the same calendar day) can each pass the guard and each dispatch onto a chain that is parked behind an owner-only decision — burning two budgeted research jobs. The fix is to grep the ledger for an undischarged DECISION-REQUEST naming the chain's idea-id as the **first** check inside the enqueue branch, before calling `enqueue_job`; a held chain is reported and skipped, never re-dispatched. Without this ordering, only an out-of-band manual read of back-entries prevents the waste — job `d9a010a4` confirmed the pattern by firing two such dispatches across the 12-12 and 12-13 windows before a manual ledger read blocked the third.

_Evidence: job `d9a010a4`_

## 2026-12-05 — Concurrent governor jobs collide on `.context/CHANGELOG.md` during rebase

When two governor-class jobs (e.g. `atlas-govern` and `mm-govern`) run concurrently and both attempt to append to `.context/CHANGELOG.md` as part of their finishing steps, the second job's `git rebase origin/main` will encounter a merge conflict on that file — the first job already committed a new entry, so the second job's local append conflicts. The symptom is a rebase failure with `CONFLICT (content): Merge conflict in .context/CHANGELOG.md` and the second job aborting before its push. Mitigation: serialize CHANGELOG writes by appending with `>>` and committing in a single atomic step before the rebase, or use a retry loop that re-appends after the rebase succeeds; alternatively, schedule governor skills with enough offset that their finishing windows do not overlap.

_Evidence: job `e880b0e6`_
