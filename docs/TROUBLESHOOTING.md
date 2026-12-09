---
id: guide-troubleshooting
type: guide
status: living
date: 2026-04-17
supersedes: []
superseded_by: null
summary: >-
  Failure-mode-first debugging guide organised by symptom, each mapped to
  root causes and exact diagnostic commands; a living document extended
  whenever a new failure is met in the wild.
---

# TROUBLESHOOTING

Common failure modes and exact debug steps. Add to this as you encounter new
failures in the wild — it's a living document.

> **How this doc is organized**: by failure *symptom*, because that's what you
> have when something breaks. Each symptom maps to one or more root causes with
> specific diagnostics.

---

## Symptom: the Desk says "The Desk's tables are not there yet"

**Cause**: the code is deployed but migration 009 (`desk_*` tables) has not
run on this database. The Desk API answers 503 with that sentence and the
runner logs `desk ledger missing; the tick is idle until migration 009 runs`
once. Nothing else is affected — the runner keeps processing jobs.

**Fix**: run the deploy's migrate step (`server-deploy` does it:
`alembic upgrade head` from the production checkout — never from the dev
repo, whose `.env` points at the production database but is not the place
migrations run from). Confirm with `alembic current` → `009`. The tick picks
the ledger up within a minute; no restart is needed.

## Symptom: a project manager never answers in the Desk chat

Work down this list:

1. **Is the Desk on?** `DESK_ENABLED=0` in `.env` makes every POST answer 409
   and stops all wakes. The page says so in a banner.
2. **Is Claude paused?** The strip at the top of the Desk shows "Claude
   paused until …"; a manager's reply is an ordinary queued job and waits
   with everything else.
3. **Did the job fail?** Open the project; failed `pm` jobs are in the
   activity feed with their error. After three tries the chat itself says
   "`<name>` did not answer after 3 tries."
   `SELECT status, error_message, created_at FROM jobs WHERE kind='pm' ORDER BY created_at DESC LIMIT 5;`
4. **Is there a manager?** `SELECT desk_id, name, status, failed_streak FROM desk_managers;`
   — a `paused` or missing manager is never woken (messages are kept).
5. **Is the tick running?** `grep "desk loop started" volumes/logs/runner.log | tail -1`.

Desk jobs are deliberately not escalated and send no Telegram card
(`.context/modules/desk/CONTEXT.md`), so a failing manager is quiet
everywhere except the Desk.

## Symptom: `https://chrispiserchia.com/api/…` returns 404 after 2026-12-02

**Cause**: intended. The public hostname forwards only `/api/projects/public`
(the landing page's one call) since the Project Desk release; every other API
path is served on the dashboard hostname only. If the public hostname still
forwards everything, Caddy has not been reloaded since the deploy:
`cd ~/Library/Application\ Support/ai-server && caddy reload --config ./Caddyfile`.

## Symptom: atlas workspace clone fails with "Resource deadlock avoided" / "bad sha1 file"

### Root cause (diagnosed 2026-10-26, jobs `af3c9443`, `fba31c7b`; recurrence 2026-10-26 10:00 job `fba31c7b-bf9f-4163-a9d9-5230d3b48865` — scheduled `atlas-advisors-ingest` tick failed on dup `.git/objects/ce/1f17e9fde…`; by the time self-diagnose ran the dup files were already gone / fsck clean, confirming transient FileProvider interference. Durable prevention still pending — see Recurrence prevention section.)

The atlas dev repo lives at `~/Documents/repos/atlas`, and macOS has
registered `~/Documents` with the iCloud Drive FileProvider
(`com.apple.file-provider-domain-id` xattr). When iCloud sync + git packfile
operations collide, FileProvider leaves behind macOS-duplicate copies of
loose objects — files named like `.git/objects/ce/<sha1> 2` (sha1 + space +
"2"). They have mode `-r--------` and NO extended attributes, versus real
objects which are `-r--r--r--@` with xattrs. `git fsck` reports them as
`bad sha1 file`.

When a workspace-tier atlas job runs, `git clone` tries to copy every file
in `.git/objects/`, including the dup files, and APFS raises
`copy-fd: read returned: Resource deadlock avoided` on the FileProvider-
backed dup — aborting the clone with `workspace creation failed for a
workspace-tier job`.

### Diagnostic

```bash
# Count dup files in atlas repo:
find ~/Documents/repos/atlas/.git/objects -name "* 2" | wc -l
# Confirm git treats them as bad:
cd ~/Documents/repos/atlas && git fsck --no-dangling 2>&1 | head
```

### Fix (very low risk)

```bash
find ~/Documents/repos/atlas/.git/objects -name "* 2" -type f -delete
# Verify:
cd /tmp && git clone ~/Documents/repos/atlas atlas-clone-test && rm -rf atlas-clone-test
```

The dup files are not valid git objects (fsck: "bad sha1 file") — git
never references them by name, so deleting them is safe. 2026-10-26
cleaned 11 such files; expect them to re-accumulate until the recurrence
is addressed.

### Variant 2026-10-27 (job `1ca653d1-0d83…`, alpha-governor): corruption lands on the REAL sha1 path, not a `* 2` dup

Deleting `* 2` files is NOT sufficient. In 1ca653d1 the clone still
failed on `.git/objects/07/6e770…1295c` after the dup pass — the real
loose object at that path had been overwritten with a FileProvider stub
(`-r--------` mode, NO extended attributes, versus healthy objects which
are `-r--r--r--@` with `com.apple.provenance` xattr). `git fsck` fails
on it with `fatal: mmap failed: Resource deadlock avoided`, but
`git cat-file -p <sha>` succeeds (different read path — inflate instead
of mmap/copy-fd), so git CAN still read the content; only `clone`/`fsck`
trip the deadlock.

**Full diagnostic + fix (very low risk):**

```bash
# 1. Clean `* 2` dups (as above).
find ~/Documents/repos/atlas/.git/objects -name "* 2" -type f -delete

# 2. Find any loose objects with FileProvider-stub fingerprint
#    (mode -r-------- + no xattrs). Healthy objects are -r--r--r--@.
find ~/Documents/repos/atlas/.git/objects \
  -type f -perm 0400 ! -name "* 2" | while read f; do
  xattr -l "$f" 2>/dev/null | grep -q . || echo "corrupt: $f"
done

# 3. For each corrupt path, rewrite to a fresh inode. `git cat-file -p`
#    still works, so content is recoverable in-place via copy-rename:
for f in <paths-from-step-2>; do
  chmod u+w "$f" && cp "$f" "$f.rescue" && rm "$f" && \
    mv "$f.rescue" "$f" && chmod 0444 "$f"
done

# 4. Verify end-to-end:
cd /tmp && rm -rf atlas-clone-test && \
  git clone ~/Documents/repos/atlas atlas-clone-test && \
  rm -rf atlas-clone-test
cd ~/Documents/repos/atlas && git fsck --no-dangling   # expect no output
```

After rewrite the file picks up the healthy `-r--r--r--@` +
`com.apple.provenance` xattr automatically (new inode, FileProvider
treats it as a brand-new local file). Rename preserves git's name-by-sha
lookup; no refs break.

### Recurrence prevention (needs user decision — NOT auto-applied)

The durable fix is to stop iCloud FileProvider from touching the git
dir. Options:
1. Rename `.git` → `.git.nosync` is NOT viable (git won't find it).
   The right pattern: move the whole `repos/` tree out of `~/Documents`
   (e.g. `~/repos/atlas`), update the atlas project manifest's
   `delivery.path`, and re-check out.
2. Or exclude `~/Documents/repos` from iCloud via System Settings →
   Apple ID → iCloud → iCloud Drive → Documents (per-folder opt-out
   isn't exposed in UI; practically means toggling Documents sync off).
3. Interim: schedule a weekly `find … -name "* 2" -delete` cron.

---

## Symptom: `_writeback` fails with `exit code 143` (SIGTERM) after server-deploy

### Root cause (diagnosed 2026-11-17, job `463e06f8`, parent `547cb86b`, self-diagnose `7026f688`; recurrence 2026-11-21, job `86c6b5bf`, parent `d0bd2b44`, self-diagnose `90d0b65c` — same timing: writeback spawned 00:19:00, SIGTERM at 00:19:10, ~10s into its run, matching the T+20s restart from step 4)

Server-deploy step 4 schedules a detached `launchctl kickstart -k …runner`
for T+20s via `nohup sleep 20`. If the parent session hits `TASK_COMPLETE`
after modifying docs, `_verify_writeback` (`src/runner/main.py`) enqueues a
`_writeback` follow-up job. That child job starts running INSIDE the same
runner process the parent just queued for restart. ~12s later SIGTERM fires;
exit code 143; `error_category=unknown`. The runner comes back cleanly; the
self-diagnose auto-escalation spawns.

**The deploy itself is unaffected** — health 200, HEAD at the target
commit, services restarted. Only the CHANGELOG-hygiene follow-up is lost,
and server-deploy step 3.5 already does that work inline if the skill is
followed properly.

See `skills/server-deploy/GOTCHAS.md` §"Recurrence 2026-11-17" for the full
story. This is a new vector of the same "20s runner-restart window" gotcha
documented three times previously.

### Diagnostics

```bash
# Confirm it's this failure mode (parent is server-deploy):
psql assistant -tAF'|' -c "SELECT j1.id, j1.created_at, j2.kind
  FROM jobs j1 JOIN jobs j2 ON j2.id = j1.parent_job_id
  WHERE j1.kind='_writeback' AND j1.status='failed'
  ORDER BY j1.created_at DESC LIMIT 5;"

# Verify deploy actually succeeded despite the failed writeback row:
curl -sf http://localhost:8080/health
git -C "/Users/alfredbot.ai.butler/Library/Application Support/ai-server" rev-parse HEAD
```

### Fix (server code, deferred to a server-patch job)

In `src/runner/main.py::_verify_writeback`, skip dispatch when the parent's
kind is `server-deploy`. Alternative: have `server-deploy`'s SKILL set
`payload.skip_writeback=true` in its task_complete emission, and have
`_verify_writeback` honor that flag. Either way, the writeback-hygiene
burden stays on server-deploy's step 3.5 (where it already belongs — the
skill ought to do all CHANGELOG writes BEFORE step 4 anyway, per the
"20s window" gotcha chain).

Blast radius: cosmetic. One failed `_writeback` job row + one spurious
self-diagnose escalation per server-deploy that happens to modify docs.
Will not corrupt the deploy; will not lose data (the modified files are
already committed by the prior session's own flow). Low urgency.

---

## Symptom: `_writeback` fails with `error_max_turns (6)` after atlas jobs

### Root cause (diagnosed 2026-08-11, job `fc483ddb`, prior instance `56c478cc`; 3rd occurrence 2026-08-13, job `dc5fad7d` — parent was `atlas-momo-research`, not `atlas-redeploy`)

Three defects compound into a loop that burns the 6-turn budget. Any atlas skill
(dev-repo topology OR workspace-isolation) whose parent has no `project_id` can
trigger it — 3rd instance was `atlas-momo-research` (isolation=workspace).

1. **Stale untracked scratch dir in a runtime clone.** `projects/atlas/.superpowers/`
   (SDD briefs + a 63KB runtime-drift CHANGELOG, created July/August, never
   `.gitignore`d) shows up in `git status --porcelain --untracked-files=all`
   every deploy. Atlas is dev-repo topology — the runtime clone should be clean,
   but this scratch state was left behind. See `projects/atlas/.superpowers/`.
   *(2026-08-13 note: dc5fad7d was NOT triggered by `.superpowers/` — payload
   pointed at the dev repo `~/Documents/repos/atlas`, where `momentum/…` files
   were staged. Defects #2 and #3 still applied.)*
2. **`_is_doc_path` doesn't recognize `.superpowers/`.** `src/runner/writeback.py`
   `_is_doc_path` classifies `.context/`, `docs/`, `CHANGELOG.md`, `CONTEXT.md`,
   `SKILL.md`, `skills/`, and top-level `.md` as docs — but not `.superpowers/`.
   So the untracked scratch is classified as "code changes without a CHANGELOG"
   and triggers writeback.
3. **Child `_writeback` session ignores `payload.cwd`.** `_verify_writeback`
   (main.py:623) correctly enqueues the child with `payload["cwd"]` pointing at
   the parent's cwd (`projects/atlas` for atlas-redeploy; `~/Documents/repos/atlas`
   for atlas-momo-research), but the child session's `_resolve_cwd`
   (session.py:704) is project_id-driven — the atlas parents have no
   `project_id` (see `psql`), so the child session starts at server root.
   The session then spends its whole 6-turn budget hunting for the referenced
   files (grep/ls/cat against the WRONG git tree) before it can edit anything.
   `max_turns: 6` has zero slack. In dc5fad7d's audit log the child ran
   `git status` in server root and found unrelated modifications
   (`docs/TROUBLESHOOTING.md`, `docs/superpowers/plans/…`,
   `skills/atlas-momo-research/SKILL.md`), then burned turns exploring
   `projects/atlas` and reading the parent's summary before hitting the ceiling.

### Status (2026-08-13; updated 2026-11-01)

**Still not fixed** — the only mitigation applied is a `max_turns` bump
(6 → 20 → 30 across versions of `skills/_writeback/SKILL.md`). The two
underlying defects — `.superpowers/` scratch triggers writeback, and the
child session ignores `payload.cwd` when the parent has no `project_id` —
remain untouched. Confirmed recurrences since the 2026-08 diagnosis:

| Date | Job | Parent | max_turns consumed |
|---|---|---|---|
| 2026-09-01 | `f6c9e375` | (various) | 6 |
| 2026-09-29 | `054408fd` | alpha-governor | 20 |
| 2026-10-01 | `3c39e6cc`, `0c04056d` | alpha-governor | 20 |
| 2026-10-02 | `0204fc1f` | alpha-governor | 20 |
| 2026-11-01 | `a3d40a1c` | alpha-governor (7012fded) | 30 |

The 2026-11-01 instance (`a3d40a1c`) matches defect #3 exactly: parent
`7012fded` had `project_id=NULL` + `payload.project_slug=atlas`,
`_verify_writeback` enqueued the child with `payload.cwd` pointing at
`~/Documents/repos/atlas` but DID NOT propagate `project_slug`. The child
had both `project_id=NULL` and no `project_slug` in payload, so
`_project_slug` returned `None`, `_resolve_cwd` returned
`settings.server_root`, and the session spent 30/30 turns in the server
repo trying to reconcile a diff about `.agents/skills/*/SKILL.md` and
`trader/evaluation/LEDGER.md` that only existed in the atlas dev repo.
Last recorded tool_use was `tail -40 projects/atlas/CHANGELOG.md` — the
session had just gathered enough context to start writing when the
turn budget expired. Bumping `max_turns` further is throwing dollars at a
cwd bug.

### Durable fix (still pending — DEV repo work)

Two options; either resolves the recurrence without a max_turns bump:

**(A)** `src/runner/main.py::_verify_writeback` — copy
`project_slug` from the parent's payload into the child's payload:
```python
parent_payload = job.payload or {}
payload = {
    "parent_job_summary": parent_summary,
    "modified_files": modified,
    "cwd": str(cwd),
}
if parent_payload.get("project_slug"):
    payload["project_slug"] = parent_payload["project_slug"]
```
`_project_slug` already honors `payload.project_slug`, so this alone
makes `_resolve_cwd` land in the right project.

**(B)** `src/runner/session.py::_resolve_cwd` — if
`job.payload.get("cwd")` resolves inside the server tree AND the job kind
is a post-step child (`_writeback`, `_learning_apply`, `_evaluate`), honor
it directly. This is the fix originally recommended in 2026-08 and would
also cover any future post-step children with a known cwd. Add a pytest
case: `_writeback` child whose parent had no `project_id` but
`payload.cwd=~/Documents/repos/atlas` must resolve to the atlas path.

Option A is smaller and surgical; option B is more general. Either must
land in `~/Documents/repos/ai-server` and ship through `server-deploy` —
production is pull-only per CLAUDE.md single-writer topology.

### Diagnostic

```bash
# Confirm the recurring failure and scope:
psql assistant -c "SELECT id, LEFT(description, 120) FROM jobs
  WHERE resolved_skill='_writeback' AND status='failed'
  ORDER BY created_at DESC LIMIT 10;"

# Look for the offending untracked scratch dir in any runtime clone:
for d in projects/*/; do
  [ -d "$d/.git" ] && (cd "$d" && git status --porcelain --untracked-files=all \
    | grep -E '^\?\? \.superpowers/' && echo "  ↑ in $d")
done
```

### Fix

**Immediate (unblocks the loop, low risk)** — decide with owner whether
`projects/atlas/.superpowers/` is disposable. If yes:
```bash
# Option A: gitignore it in the dev repo (~/Documents/repos/atlas) — permanent
echo '.superpowers/' >> .gitignore  # in dev repo, commit, deploy via atlas-redeploy
# Option B: delete the runtime clone's stale copy (transient, will not recur if A is done)
rm -rf 'projects/atlas/.superpowers'
```

**Server-code (MEDIUM — do in DEV repo `~/Documents/repos/ai-server`)**
- `src/runner/writeback.py::_is_doc_path` — add `path.startswith(".superpowers/")`
  to the doc classification (SDD scratch is documentation, not code).
- `src/runner/session.py` around line 578 — honor `payload.get("cwd")` when it
  exists and resolves under `settings.server_root`. Post-step children like
  `_writeback` know the correct cwd; `_resolve_cwd`'s project_id-only lookup
  loses that signal when the parent has no `project_id`.
- `skills/_writeback/SKILL.md` frontmatter — raise `max_turns` from 6 to 12.
  A healthy write-back is git-status → read CHANGELOG → read PROTOCOL → maybe
  read parent audit log → Edit → commit — 6 turns is the minimum with zero
  headroom for a large CHANGELOG or a wrong initial cwd.

### Prevention

Add a `pytest` case covering: (a) `.superpowers/` files classified as docs;
(b) session honors `payload.cwd` under `server_root`. Also consider surfacing
`_writeback` failures to owner directly — right now they escalate silently to
`self-diagnose` and don't reach the user.

---

## Symptom: a job times out and nothing follows — no retry, no self-diagnose

### Root cause (fixed 2026-08-07)

`_process_job`'s `asyncio.TimeoutError` branch failed the job and returned
WITHOUT the escalation post-step — unlike the generic `except Exception`
branch. Every `Session timed out` failure was a dead end regardless of the
skill's `escalation.on_failure` config. Fixed by mirroring the generic
branch (refetch + `_maybe_escalate`); `tests/test_timeout_escalation.py`
pins the contract. **The pattern to watch** (3rd instance now: post_review
0/516, task-less deploy DMs, this): a post-step added to one branch of
`_process_job` and silently missing from a sibling branch. When adding a
post-step, grep every `except` in `_process_job`.

### Diagnostics

```bash
# timed-out jobs with no escalation child:
psql assistant -c "SELECT LEFT(j.id::text,8), j.resolved_skill FROM jobs j
  WHERE j.error_message='Session timed out'
  AND NOT EXISTS (SELECT 1 FROM jobs c
    WHERE c.payload->>'escalated_from' = j.id::text);"
```

## Symptom: a runtime doc written in production never shows up on `origin/runtime-learnings`

### Root cause (diagnosed 2026-08-07)

`scripts/sync-learnings.sh` publishes **tracked modified** doc files only —
untracked files are deliberately skipped ("untracked skill dirs come through
new-skill's own commit path"). A prod session that creates a NEW doc file
inside an EXISTING skill dir (e.g. `skills/atlas-evaluate/GOTCHAS.md`, born
untracked during the first live evaluator runs) strands forever: the hourly
timer logs "nothing to publish" while `git status` shows `??` for the file.

### Diagnostics

```bash
cd "$HOME/Library/Application Support/ai-server"
git status --short | grep '^??'      # any untracked doc = stranded
tail -20 volumes/logs/sync-learnings.out.log   # "nothing to publish" ≠ clean
```

### Fix (rescue pattern)

Commit the file's content in the DEV repo (tracked, with a provenance note),
push, THEN `rm` the prod untracked copy — in that order, so the next
deploy's ff-only pull can't collide with the now-tracked path. Never commit
in prod (pre-commit guard). Related check while you're there: `git log
--oneline origin/main..origin/runtime-learnings` — the dev-side merge of the
learnings branch is manual and silently piles up (29 commits between
07-28 and 08-07).

## Symptom: a TRACKED prod doc edit is never published — log says "non-doc drift"

### Root cause (diagnosed 2026-08-17)

Distinct from the untracked case above: the file IS tracked and IS modified,
but its path is outside `ALLOWLIST` in `scripts/sync-learnings.sh` (line 35).
The allowlist is `.context/*.md`, `.context/modules/*/*.md`,
`.context/modules/*/skills/*.md`, `skills/*/*.md`, and the two
`Troubleshooting.md` spellings — **and nothing else**. So a prod session that
edits any of these strands its work forever:

- `docs/superpowers/plans/*.md`  ← observed: 17 lines of P4/P5 status written
  2026-08-03, still unpublished 2026-08-17 (14 days, ~330 hourly runs)
- `docs/*.md` other than TROUBLESHOOTING (`README.md`, `EVALUATION_*.md`, …)
- `MISSION.md`, `CLAUDE.md`, any top-level `*.md`
- `.context/org/**` below the `modules/` pattern

The hourly timer keeps succeeding — it publishes the allowlisted files and
logs the rest as a non-fatal `WARNING`. Exit code stays 0, so nothing alerts.
**"sync-learnings is green" does not mean "prod has no stranded work."**

### Diagnostics

```bash
cd "$HOME/Library/Application Support/ai-server"
git status --short                      # tracked ' M' outside the allowlist = stranded
grep -c "non-doc drift" volumes/logs/sync-learnings.out.log   # how long it's been warning
git diff --stat                         # what is actually sitting there
```

### Fix (rescue pattern)

Same as above but simpler, since the file is tracked: capture the diff in
prod (`git diff -- <path> > /tmp/drift.patch`), `git apply --3way` it in the
DEV repo, commit with a provenance note, push. The next deploy's ff-only
pull then reconciles prod's working tree.

**Open gap (not fixed):** widening `ALLOWLIST` would let prod auto-publish
plan/MISSION edits, which cuts against the single-writer topology's intent —
it's a deliberate decision, not an oversight to patch blindly. Until someone
decides, the WARNING is the only signal, and it is log-only. Consider either
(a) an explicit owner decision to add `docs/superpowers/plans/*.md`, or
(b) making non-doc drift older than N days a heartbeat/alert condition.

## Symptom: `jobs.review_outcome` is NULL for every job / post-review "never runs"

### Root cause (fixed 2026-08-05 — keep for the pattern)

`_process_job` post-steps that key on `job.resolved_skill` were reading the
ORM instance loaded BEFORE `run_session`; the session stamps
`resolved_skill` via a separate DB session, so the detached instance never
saw it and `_maybe_review` returned early — for every job since inception
(0/516). Fixed by refetching the Job row after completion. **The pattern to
watch**: any post-step reading a column the session wrote must use the
refreshed instance, not the pre-session one — a stale attr on a detached
instance fails silently, not loudly.

### Diagnostics

```bash
psql assistant -c "SELECT review_outcome, count(*) FROM jobs WHERE
  resolved_skill IN ('app-patch','server-patch','atlas-build') GROUP BY 1;"
# all-NULL after 2026-08-05 deploy = regression; check audit log for
# post_review_skipped events (reason=stale_head is the wrong-diff guard,
# not a regression — it means the canonical ff-sync failed or nothing
# was committed). A blocker/error verdict is a `post_review_flagged` audit
# event + `review_flagged` task DM; the job stays `completed` (post_review
# FLAGS, it does not park — the merge gate is the in-session code-review
# before the push, not this after-the-fact second belt).
```
## Symptom: `_learning_apply` job fails with `error_max_turns: Reached maximum number of turns (6)`

### Root cause

The `_learning_apply` skill has a tight `max_turns: 6` budget. Happy path uses
~5 tool calls (ls → grep marker → date → Edit → git commit). Any exploratory
detour blows the budget. Common trigger: the target module's
`skills/<CATEGORY>.md` is missing the `<!-- APPEND_ENTRIES_BELOW -->` marker.
The skill's own Step 3 says "if the marker is missing, just append at end",
but models often instead wander to check other modules' files and burn the
turn budget.

### Fix

1. Ensure the target file has the marker:
   ```bash
   grep -l APPEND_ENTRIES_BELOW .context/modules/*/skills/*.md
   ```
   If any file is missing from that list, either re-run
   `bash scripts/seed-module-skills.sh` (safe on empty stubs — never
   overwrites existing content) or manually insert
   `<!-- Append entries below this marker. Do not delete the marker. -->`
   followed by `<!-- APPEND_ENTRIES_BELOW -->` near the top of the file,
   before any existing entries.
2. If it recurs even with markers in place, raise `max_turns` in
   `skills/_learning_apply/SKILL.md` (must be committed in the DEV repo, then
   deployed — skill frontmatter is server code).

### Deeper root cause (2026-08-02 update)

Even when the payload includes `module: <name>` and the target file has the
marker, the skill still exhausts its 6-turn budget. Reason: `session.py` passes
only `job.description` as the model's user message (see
`_run_in_process(job_id, job.description, options)` at L881+). The skill's
"Payload you will receive" section is aspirational — the payload dict is used
for internal skill config overrides only. The model must infer `module` from
the description string, which usually forces at least three exploratory
tool calls (`ls .context/modules/`, cat parent summary, `ls skills/`) before
the mandatory read/edit/commit sequence — right at or above the 6-turn cap.

**Fix (medium risk, server-code)**: either

1. Inline the payload into the description at enqueue time in
   `src/runner/learning.py` (e.g., prefix
   `"[module=runner category=GOTCHA] Apply learning: ..."`), or
2. In `session.py`, when the job kind starts with `_` (internal), append a
   `\n\n## Payload\n\n<json>` block to the user prompt so the skill sees
   what it was told to expect, or
3. Raise `max_turns` on `_learning_apply` to 10 (buys headroom but doesn't
   fix the misleading skill prompt).

### Incidents

- `912237f7` (2026-08-01) — target `runner/PATTERNS.md` missing marker.
  Diagnosed by `f13d03a6`.
- `30d66555` (2026-08-02) — target `runner/GOTCHAS.md` HAD marker and payload
  HAD `module=runner`, but the model didn't see the payload and burned turns
  exploring modules. Diagnosed + entry manually applied by self-diagnose
  `6c281518`. This is the "deeper root cause" recurrence — server-code fix now
  warranted.
- `e8b05830` (2026-08-03) — same recurrence. Payload had `module=runner`, target
  file had marker, but the model spent turns 1–2 cat'ing the parent job's
  summary to "discover" the module, then reached the `Edit` on turn 6 and hit
  the wall before the `git commit`. The Edit itself SUCCEEDED — the GOTCHAS
  entry is in-tree at line 17 and will flow via `sync-learnings.sh` to
  `origin/runtime-learnings`. Only the commit step was lost. Diagnosed by
  self-diagnose `64d5cb30`. Server-code fix still pending in dev repo (raise
  `max_turns` to 10 AND inline payload into description at enqueue in
  `src/runner/learning.py`).

---

## Symptom: `/task` submitted, shows "queued", then `failed` quickly with generic error

### Quick triage commands

```bash
cd "$HOME/Library/Application Support/ai-server"

# 1. Find the failed job
psql assistant -c "SELECT id, kind, status, error_message, LEFT(description, 60) AS desc FROM jobs ORDER BY created_at DESC LIMIT 5;"

# 2. Get the full audit log for the failed job
JOB_ID=<paste-full-uuid-from-above>
cat "volumes/audit_log/${JOB_ID}.jsonl" | head -40

# 3. Check the runner's process log at the time of failure
grep -A 5 "${JOB_ID:0:8}" volumes/logs/runner.log | head -40
```

### Root cause #1: Claude Code CLI not logged in

**Diagnostic**: audit log shows `job_failed` within 1–2 seconds with error mentioning auth/credentials. Since 2026-11-30 the job ends `failed` with `terminal_reason=auth_expired` and error text `session error (…): Not logged in · Please run /login`, and it is not escalated. The credential canary (`volumes/logs/credential-canary.log`, daily 06:50) also reports `verdict rc=2` and DMs you. **Before 2026-11-30 the same lapse recorded every job `completed`** (with `terminal_reason=error`, 1 turn, $0). For rows from 2026-11-23 → 11-30, read `terminal_reason` and `cost_usd_list`, not `status`.

**Fix**:
```bash
# Run this at the Mac's console (not over SSH without display)
claude login
# Pick your Max plan account, complete browser flow
claude --version   # verify it prints something
```

After login, restart the runner (launchd owns it; `scripts/run.sh` refuses `start`/`restart` when the launchd units exist):
```bash
launchctl kickstart -k gui/$UID/com.assistant.runner
```
Then confirm with the canary: `pipenv run python -m src.runner.credential_canary` (exit 0 = PASS).

### Root cause #2: `ANTHROPIC_API_KEY` leaked into the environment

**Diagnostic**:
```bash
# Inside the runner's environment:
ps auxww | grep "runner.main" | head -1
# Then look for ANTHROPIC_API_KEY in any shell rc:
grep -rn "ANTHROPIC_API_KEY" ~/.zshrc ~/.zprofile ~/.bashrc ~/.bash_profile ~/.profile 2>/dev/null
```

If any output, remove those lines (`vi` them). The runner's `_check_subscription_auth()` should have aborted with a loud error on startup; if it didn't, the env var got set *after* startup (e.g., by the plist's Environment). Also check:

```bash
cat ~/Library/LaunchAgents/com.assistant.runner.plist | grep -A 2 ANTHROPIC
```

If set there, re-run `bash scripts/install-launchd.sh uninstall && bash scripts/install-launchd.sh`.

### Root cause #3: SDK version mismatch / missing tools

**Diagnostic**: audit log has a `tool_use` event with a tool name, then an immediate `tool_result` with `is_error: true` and a message like "Tool not found" or similar.

**Fix**:
```bash
pipenv run pip show claude-agent-sdk
# Expect: Version: 0.1.60 or higher
# If lower, upgrade:
pipenv install "claude-agent-sdk>=0.1.60"
bash scripts/run.sh restart
```

If the SDK version is current but specific tools (WebSearch, WebFetch) still fail: the subscription tier may not include those tools. On Max 5x and up they should be available. Ping @userinfobot on Telegram to confirm your plan.

### Root cause #4: `projects/research/` bootstrap fails on first run

**Diagnostic**: audit log shows the skill reached the `mkdir -p projects/research` step but then stalled or errored.

**Most likely**: the ai-server repo root has a `.gitignore` rule that excludes `projects/*/`, which is *correct* behavior — the child `projects/research/` git repo is separate from ai-server. But if the Bash tool ran `git add` from the wrong cwd, it won't find anything to commit.

**Fix**: the skill explicitly `cd`'s into `projects/research/` before `git commit`. If that's not happening, it's a skill-prompt bug. Patch `skills/research-report/SKILL.md` to be more explicit:

```
7. Commit the new report. IMPORTANT: this runs git inside the
   projects/research/ directory, which is its OWN git repo (separate from
   ai-server). Always use the subshell form:

       ( cd projects/research && git add . && git commit -m "Research: <title>" )

   Never run `git commit` from the server root for this purpose.
```

### Root cause #5: Claude decided the job was ambiguous and called `AskUserQuestion` but nothing consumed the question

**Diagnostic**: audit log shows `tool_use` with `tool_name: AskUserQuestion`, job status stuck at `running` (not `awaiting_user`), no Telegram prompt arrives.

**Status**: RESOLVED. `AskUserQuestion` was removed from all skills' `required_tools` lists, and since 2026-10-29 (E2) from the DEFAULT list too — `registry.skills.DEFAULT_REQUIRED_TOOLS` feeds skills without a `required_tools:` line and the generic no-skill task, so a session can only call it if its skill declares it. The `awaiting_user` job status exists in the runner but no skill currently uses it. If a future skill needs interactive clarification, it would need to re-add `AskUserQuestion` to its tools and wire the prompt through Telegram (not yet implemented).

### Root cause #6: `audit_log.append()` `kind` parameter collision

**Diagnostic**: runner.log shows `TypeError: append() got multiple values for argument 'kind'` in `session.py:run_session`. Jobs fail within 1 second. `volumes/audit_log/` is empty (no `.jsonl` files created at all).

**Root cause**: `audit_log.append(job_id, kind, **fields)` takes `kind` as its second positional argument. If any caller also passes `kind=` as a keyword in `**fields`, Python raises `TypeError`. This happened in the `job_started` call: `audit_log.append(job_id, "job_started", ..., kind=job.kind)`.

**Fix**: already applied — renamed the keyword to `job_kind=job.kind`. If you see this pattern elsewhere, use `job_kind` instead of `kind` in `**fields`.

**Prevention**: avoid naming any keyword argument `kind` when calling `audit_log.append()`.

---

## Symptom: job gets stuck in `running` state and never completes or fails

**Diagnostic**:
```bash
# How long has it been running?
psql assistant -c "SELECT id, started_at, NOW() - started_at AS elapsed FROM jobs WHERE status = 'running';"
```

If elapsed > SESSION_TIMEOUT_SECONDS (default 1800s / 30min) and nothing happened: the timeout didn't fire. Likely runner process died or is stuck.

**Fix**:
```bash
bash scripts/run.sh status
# If runner is "not running" but left a stuck row:
psql assistant -c "UPDATE jobs SET status = 'failed', error_message = 'runner crashed' WHERE status = 'running';"
bash scripts/run.sh start
```

Automated stuck-job recovery (`_stuck_task_recovery_loop`) was planned for Phase 5 but deferred. Manual recovery via the SQL command above is the current approach.

---

## Symptom: Telegram bot never DMs the result, even though the job completed

**Diagnostic**:
```bash
# Bot alive?
bash scripts/run.sh status

# Is the outbox listener alive and draining? (A6, 2026-10-21)
grep "outbox" volumes/logs/bot.log | tail -10

# Is there a notifications row for the job, and what happened to it?
psql assistant -c "SELECT id, notice_kind, status, attempts, last_error, sent_at FROM notifications WHERE subject_id = '<job_id>' ORDER BY created_at DESC;"
```

**Fix**: since Observability Phase 1 (A5/A6, 2026-10-21) the runner writes a `notifications` row for every completion/failure DM and the bot's `_outbox_listener` delivers it on a `notify:outbox` nudge or its 30 s poll — a bot restart no longer loses the DM, and the row's `status` says what happened (full checklist: "no completion/failure DM" at the end of this file). The in-process `_job_to_chat` map only matters with `NOTIFY_OUTBOX=0`: there the legacy `jobs:done` renderer is the sender, a restart between submit and finish loses the mapping, and the workaround is `/status <prefix>` in Telegram or the dashboard.

---

## Symptom: Quota pause triggered incorrectly (Claude Code CLI returned an error that wasn't actually a quota issue)

**Diagnostic**:
```bash
redis-cli get quota:paused_until   # if set, we're paused
redis-cli get quota:last_reason    # why we think we're paused
redis-cli get quota:last_source    # "vendor" = a RateLimitEvent carried the reset time; "estimated" = heuristic/default window (A3)

# Find the job that triggered the pause
grep "quota exhausted" volumes/logs/runner.log | tail -5
```

If the "reason" is clearly not a quota issue (e.g., a network error, a bad tool call):

**Fix**:
```bash
# Clear the pause via Telegram:
/resume
# Or manually:
redis-cli del quota:paused_until quota:last_reason
```

Then improve the quota detection in `src/runner/quota.py:detect_quota_error` to not match whatever false-positive string it hit. Update `tests/test_pure_functions.py` with a case for the false positive so it can't regress.

---

## Symptom: Job fails with `exit code 1 / Error: Session ID <uuid> is already in use` immediately after a quota pause/resume

### Root cause (diagnosed 2026-08-23, job `48ad692d` — atlas-report for NOW, self-diagnose escalation `3a508167`)

Recurring bug — 22 hits in `volumes/logs/runner.err.log` at time of diagnosis.

**Also affects preflight-rejected jobs, not just post-work QuotaExhausted.**
Second confirmed instance 2026-08-23: `_learning_apply` child job `46acc317`
(escalation `b8767cb3`). Preflight `rate_limit_status: rejected` fired
BEFORE any Claude work was possible — yet the session file
`~/.claude/projects/-Users-...-ai-server/46acc317-....jsonl` was created
anyway (the SDK subprocess spawns and registers the session_id even when
the run is aborted on quota preflight). Retry ~1h37m later hit the same
`Session ID … is already in use` collision. Unlike the atlas case, no
deliverable existed to salvage — the learning was applied manually as
remediation. Same fix options (rotate session_id or short-circuit-on-
already-in-use) apply to both variants.

**Third confirmed instance 2026-08-23** (same batch): `_learning_apply`
child job `b96a4976` (escalation `f50705a0`, parent `fd233e64` atlas-report
META). Identical shape to `46acc317` — preflight quota-reject at 16:23:49
registered the session file, retry at 18:00:20 hit
`Session ID b96a4976-… is already in use`. No deliverable to salvage; the
learning was applied manually to `skills/atlas-report/GOTCHAS.md`
("Subagent text-format mismatch ≠ file write failure"). The same batch
of resumed `_learning_apply` jobs at 18:00:20 (`46acc317`, `b96a4976`,
`15ffc401`) all failed identically — confirming this is deterministic for
any job whose first attempt hit preflight rejection. Live counter:
`grep -c "Session ID .* is already in use" volumes/logs/runner.err.log`
= 22 as of last diagnosis run.

**Fourth confirmed instance (same 18:00:20 batch, re-diagnosed 2026-08-23
by escalation `7613573f` for `15ffc401`)**: identical shape to `46acc317` /
`b96a4976`. Payload was `module=project`, so `_learning_apply` would have
short-circuited per its SKILL.md ("skip applying — log a note and exit")
even if the session had been allowed to spawn — no deliverable to salvage.
Orphan CLI session state for `15ffc401` was cleaned by the escalation
(`~/.claude/projects/…/15ffc401-….jsonl`,
`~/.claude/session-env/15ffc401-…/`) — hygiene only, does not fix the bug.

**Still unfixed 2026-10-22 — live counter 52 hits in runner.err.log, 61
failed-with-exit-code-1 jobs in the DB.** Latest instance: `c1f0c44d`
alpha-research for atlas A-0020 cycle 1 (self-diagnose escalation
`6c0d5a68`). First attempt dispatched 01:03:42Z under alpha-governor
`edb2f081`; model was Opus at utilization 0.91 on entry (window=five_hour)
and climbed to 0.99 over seven minutes while the session was actively
editing `run_cycle.py`. At 01:11:05Z the window flipped to `rejected`
mid-edit → `QuotaExhausted` → LPUSHed to QUEUE_JOBS with status=queued.
Runner picked the same `job_id` back up at 04:18:33Z (post reset_at
04:30Z), opened a fresh workspace clone, and the Claude CLI died 5
seconds in with the classic `Session ID c1f0c44d-… is already in use`.
No deliverable landed — the first attempt had only written one partial
edit to the workspace clone (not pushed), and the second attempt died
before any work. Parent governor chain is live, so a fresh governor
cycle will re-dispatch A-0020 cycle 1 with a new `job_id`. **No manual
remediation applied here** — matches instance #2/#3 pattern (no
deliverable to salvage, do not fake-succeed). The underlying server-patch
(rotate session_id on requeue, OR detect "Session ID … already in use" on
retry and short-circuit) remains unimplemented.

Sequence:
1. Job runs to actual completion (in the 48ad692d case: business lens saved
   16:14, technical lens saved 16:19, aggregate report saved 16:23 with score
   100.00, learn entry filed) — all deliverables persisted to the atlas DB.
2. A post-work API call (e.g. the `atlas-dash learn …` invocation) trips the
   five-hour rate limit. `quota.QuotaExhausted` fires in `_process_job`
   (`src/runner/main.py:427-439`).
3. The exception handler pauses the queue, LPUSHes the SAME `job_id` back on
   `QUEUE_JOBS`, and sets Job.status=`queued`.
4. When the pause lifts (~30s later in this case; the pause was actually short
   because reset was near), the runner pops the same job_id and calls
   `session.run_session(job)`.
5. Claude Code SDK uses `job_id` as the `session_id` for the subprocess. The
   bundled CLI has already registered that session_id from step 1 and rejects:
   `Error: Session ID 48ad692d-... is already in use.` → exit 1 → job marked
   `failed` → self-diagnose escalation spawned.

Net effect: the job's real work already succeeded and is persisted, but the
Job row shows `failed` and an escalation fires. Telegram/UI shows a red
failure for a job whose deliverable is live.

### Diagnostic

```bash
# Confirm session-ID collision is the actual failure mode:
grep -c "Session ID .* is already in use" volumes/logs/runner.err.log

# For a specific job, check if it was requeued after quota:
grep -E "job_requeued_for_quota|Session ID <job_id_prefix>" \
    volumes/audit_log/<job_id>.jsonl volumes/logs/runner.err.log

# Verify the actual deliverable landed (atlas example):
psql "$DATABASE_URL" -c "SELECT id, kind, title, created_at FROM reports \
    WHERE asset_id=(SELECT id FROM assets WHERE symbol='<SYMBOL>') \
    AND created_at > NOW() - INTERVAL '2 hours' ORDER BY created_at DESC;"
```

### Fix (server-patch, not yet implemented — Phase 5)

Two options, pick one:

1. **Rotate session_id on requeue.** In `src/runner/main.py:427-439`
   `QuotaExhausted` handler, before LPUSHing, allocate a new `session_id`
   for the retry (either a fresh column on `Job`, or pass it explicitly to
   `session.run_session`). Then `session.py` uses `job.session_id or job.id`
   for the Claude Code subprocess.
2. **Detect completion before requeue.** If the job's writeback/deliverable
   has already landed (e.g. Job.result populated, or skill-specific "already
   saved" check), mark `succeeded` instead of requeueing. Less general.

Also worth doing regardless: catch the specific `"Session ID ... is already
in use"` error string in `session._run_in_process` and treat as "session
already ran to completion — mark job succeeded, skip re-invocation."

### Immediate remediation for a stuck job

If you've verified the deliverable is on disk:
```bash
psql assistant -c "UPDATE jobs SET status='succeeded', \
    error_message=NULL, completed_at=NOW() \
    WHERE id='<job_id>' AND status='failed';"
# Cancel the spurious escalation:
psql assistant -c "UPDATE jobs SET status='cancelled' \
    WHERE id='<escalation_child_job_id>' AND status IN ('queued','running');"
```

---

## Symptom: `_writeback` child jobs spawning on every job (noisy)

**Diagnostic**:
```bash
psql assistant -c "SELECT kind, COUNT(*) FROM jobs WHERE created_at > NOW() - INTERVAL '1 day' GROUP BY kind;"
# If lots of _writeback jobs compared to other kinds, the verification is over-triggering.
```

**Root cause**: `_is_doc_path` in `src/runner/writeback.py` doesn't recognize a file pattern that should be a doc. Common culprits:

- Python-tooling-generated files (pyproject.toml lockfiles, __pycache__/, .ruff_cache)
- Editor temp files (.DS_Store, .swp)
- Log files that are git-tracked for some reason

**Fix**: extend `_is_doc_path` or add patterns to `.gitignore`. Preferred: `.gitignore` — the files shouldn't be in git status at all.

```bash
echo "__pycache__/" >> .gitignore
echo ".DS_Store" >> .gitignore
echo "*.pyc" >> .gitignore
echo ".ruff_cache/" >> .gitignore
```

Then run:
```bash
git rm -r --cached __pycache__/ .ruff_cache/ 2>/dev/null
git commit -m "Tighten .gitignore to prevent writeback false positives"
git push
```

On the Mac Mini, `git pull` + restart runner. Verify by submitting a chat (shouldn't trigger `_writeback`):
```
/chat hello
```

---

## Symptom: Dashboard shows jobs but `/api/jobs/<id>` returns 404

**Diagnostic**: the prefix matcher (`find_job_by_prefix` in `src/gateway/jobs.py`) requires a unique prefix. If two jobs share the first 8 characters of their UUIDs (extremely unlikely but possible), it returns None for ambiguous.

**Fix**: use the full UUID in the URL, or pass a longer prefix (10+ chars virtually guarantees uniqueness).

---

## Symptom: Runner keeps restarting (launchd throttling kicks in)

**Diagnostic**:
```bash
launchctl list | grep com.assistant
# Look for a non-zero exit status in the third column
```

```bash
tail -100 volumes/logs/runner.err.log
# The actual exception
```

**Common causes**:

1. **Postgres/Redis not running** — `brew services start postgresql@15 redis`
2. **Migration not applied** — `pipenv run alembic upgrade head`
3. **Python imports failing** — missing dep: `pipenv install`
4. **ANTHROPIC_API_KEY set** — see Root cause #2 above
5. **claude CLI missing** — reinstall: `curl -fsSL https://claude.ai/install.sh | bash`

launchd's `ThrottleInterval` is 30s (set in the plist). If it restarts 3+ times in a row, macOS may back off longer. Uninstall and reinstall after fixing:
```bash
bash scripts/install-launchd.sh uninstall
# fix the underlying issue
bash scripts/install-launchd.sh
```

---

## Symptom: "permission denied" errors on file read/write inside `~/Documents/`

**Root cause**: macOS Transparency / Consent / Control (TCC) gates `~/Documents/`, `~/Desktop/`, `~/Downloads/` behind Full Disk Access. This is the bug that broke your old mac-mini-ai-server setup.

**Fix**: move the server out of `~/Documents/`:
```bash
# Stop everything
cd "$(location-of-ai-server)"
bash scripts/run.sh stop
bash scripts/install-launchd.sh uninstall 2>/dev/null || true

# Move
mv "$(location-of-ai-server)" "$HOME/Library/Application Support/ai-server"
cd "$HOME/Library/Application Support/ai-server"

# Update SERVER_ROOT in .env
sed -i.bak 's|.*SERVER_ROOT=.*|SERVER_ROOT=/Users/chris/Library/Application Support/ai-server|' .env
rm -f .env.bak

# Rebuild venv (hardcoded paths inside)
pipenv --rm
pipenv install --dev

# Restart
bash scripts/run.sh start
bash scripts/install-launchd.sh
```

---

## Symptom: Can't figure out what went wrong — where do I look?

Always start here, in this order:

1. `volumes/audit_log/<job_id>.jsonl` — ground truth of what the agent did
2. `volumes/audit_log/<job_id>.summary.md` — if present, Claude's own post-hoc summary
3. `volumes/logs/runner.log` — runner-level events around the job
4. `volumes/logs/runner.err.log` — crashes and stack traces
5. `volumes/logs/bot.log` / `volumes/logs/web.log` — the gateway that submitted it
6. `psql assistant` queries on `jobs` table — state at DB level
7. `redis-cli keys "quota:*"` — quota pause state
8. `launchctl list | grep com.assistant` — process supervisor state

Paste any of these into a Claude Code session along with this file and the
relevant skill's SKILL.md, and it'll usually diagnose in one turn.

---

## Symptom: Telegram handler crashes with "Can't parse entities: can't find end of the entity starting at byte offset N"

**Diagnostic**: `bot.err.log` shows `sendMessage "HTTP/1.1 400 Bad Request"` responses. `@_error_safe` retries once, then self-diagnose fires. The failing handler (e.g. `cmd_jobs`, `cmd_status`) sends a message with `parse_mode="Markdown"`.

### Root cause

The handler interpolates a string containing an unescaped Markdown-special character (`_`, `*`, `` ` ``, `[`) into the outgoing message. Telegram's legacy Markdown parser then treats the character as the start of an entity it can never close. Common culprit: skill/kind names that start with underscore (`_writeback`) inserted without running through `_esc_md()`.

Example offender (`src/gateway/telegram_bot.py:810-813`):

```python
skill = j.resolved_skill or j.kind            # may be "_writeback"
desc = _esc_md(j.description[:40])            # escaped
...
line = f"`{prefix}` {icon} {skill} — {desc}{task_ref}"   # skill NOT escaped
```

When any of the listed jobs has `kind='_writeback'` (or similarly `_`-prefixed), the leading underscore opens an italic run that the parser can't terminate.

### Fix

Wrap every piece of user- or DB-controlled text in `_esc_md()` before it reaches a Markdown-parsed message. In `cmd_jobs`, change:

```python
skill = j.resolved_skill or j.kind
```

to

```python
skill = _esc_md(j.resolved_skill or j.kind)
```

Audit sibling handlers (`cmd_status`, `cmd_tasks`, callback renderers) for the same pattern — anywhere DB text lands inside an f-string with `parse_mode="Markdown"`.

### Prevention

- Treat `_esc_md()` as mandatory for every dynamic value in a Markdown-formatted message, not just `description` fields.
- Alternative: render with `parse_mode=None` for structural messages, reserving Markdown for places where the *formatting* is Claude-authored.
- Consider adding a unit test that asserts each command renderer produces a Markdown-valid payload when given fixture rows whose text includes `_`, `*`, `[`, `` ` ``.

---

## Symptom: self-diagnose fires for a god sentinel job that died with exit code 143 (SIGTERM)

### Diagnostic

Escalation L2 self-diagnose runs with description
`Self-diagnose: job <id> (god) failed. Error: unknown`. The failed job's audit
log ends with `job_failed` carrying
`Command failed with exit code 143 (exit code: 143)` and runner.err.log shows
`claude_agent_sdk._internal.query:Fatal error in message reader: Command failed
with exit code 143`. The job's `description` is the fixed literal
`Continue to the next phase of the plan.` and `created_by` starts with
`auto-continue:<parent-job-id>` — i.e. this was an auto-continue sentinel.

Then check whether a competing user-created job exists for the same task:

```bash
psql assistant -c "SELECT id, kind, status, created_by, LEFT(description,60), started_at
                   FROM jobs WHERE task_id = '<task-id-of-failed-job>'
                   ORDER BY created_at;"
```

If a `god` job with `created_by='telegram:*'` was enqueued in the same minute
(likely a few seconds *before* the sentinel started) and is now `running`, that
job's arrival is almost certainly why the sentinel was killed.

### Root cause

Two defects compose:

1. The **task-hijack sentinel** is the very defect documented in
   `.context/modules/runner/skills/GOTCHAS.md` (2026-07-11 entry
   "Brainstorming clarifying questions get 'Continue to next phase' hijacked").
   The sentinel should never have been enqueued — brainstorming failed to emit
   `task_question`, the runner fell through to auto-continue, and the resulting
   job has no task context.
2. When the sentinel is killed (SIGTERM from the runner because a fresher user
   job arrived, or a manual `/cancel`), the failure path in `main.py`
   unconditionally spawns an L2 self-diagnose child even though the "failure"
   is an intentional cancellation of a hijack job. Self-diagnose then wastes
   turns diagnosing a false positive.

### Fix

**None at the moment.** The sentinel job's death is the desired outcome. The
user's concurrent job (usually a fresh `god` request that explicitly asks about
the same task) is already running and will produce the real answer. Close this
diagnose job with a note. Do **not** attempt to fix the sentinel — it was
correctly euthanised.

### Prevention (requires server-patch)

1. In `_update_task_after_job` (src/runner/main.py, auto-continue branch,
   L676-L709): before enqueuing a sentinel, check whether the task already has
   a queued or running job created by a human channel (`created_by LIKE
   'telegram:%'` or `'web:%'`). If so, skip the sentinel — the user's job will
   drive the task forward.
2. In the L2 escalation path (main.py around L494-L500): skip self-diagnose
   spawn when the failed job's `error_message` starts with
   `Command failed with exit code 143` **and** `created_by LIKE
   'auto-continue:%'`. A SIGTERM'd sentinel is not a defect worth escalating.
3. Longer-term: fix the upstream brainstorming/auto-continue defect so
   sentinels are never enqueued for tasks that were waiting on a clarifying
   question (see the 2026-07-11 GOTCHAS entry for the full plan).

_First occurrence 2026-07-11: job `5ef4d36d` (sentinel for task
`20daab34`), killed 3 minutes into a session where it had correctly
self-identified as the hijack case and was about to fix the defect. User job
`184b480f` (enqueued 36s earlier from Telegram) is the real work; the
escalation into `5f7d8f62` was a false positive._

---

## Symptom: self-diagnose fires for `_evaluate` child of a successful `server-deploy` (exit 143)

### Diagnostic

Escalation L2 self-diagnose runs with description
`Self-diagnose: job <id> (_evaluate) failed. Error: unknown`. The failed
job's `kind` is `_evaluate`, `parent_job_id` points to a `god`/`task` job
whose skill was `server-deploy` and whose summary contains phrases like
"Runner restart is scheduled detached in ~20s". The audit log ends with 1–3
tool_uses (typically reading SYSTEM.md and a `git log`) and then
`job_failed` carrying `Command failed with exit code 143 (exit code: 143)`
within 5–15 seconds of `job_started`. runner.err.log around the same
timestamp shows
`claude_agent_sdk._internal.query:Fatal error in message reader: Command
failed with exit code 143` plus SQLAlchemy pool teardown errors ("attached
to a different loop", "unknown protocol state 3") — the signature of an
in-flight event loop being torn down by a process restart.

### Root cause

`server-deploy` schedules a detached self-restart (~20s after it returns)
so the runner reloads new code. The runner marks the deploy task
successful, then the acceptance evaluator (`_evaluate`) is enqueued as a
child. The evaluator's Claude Agent SDK CLI subprocess is a grandchild of
the runner. When the scheduled restart fires, the runner's process group
is SIGTERM'd — killing the evaluator's CLI subprocess with exit 143. The
failure path in `main.py` unconditionally spawns an L2 self-diagnose on
the "failed" evaluator, producing this false positive.

The parent deploy actually succeeded. No user-visible work was lost.

### Fix

**None required.** Close this diagnose job with a note. Verify the deploy
worked (last commit SHA + healthcheck):

```bash
cd "/Users/alfredbot.ai.butler/Library/Application Support/ai-server" \
  && git log --oneline -3 && curl -sf http://localhost:8081/health
```

If both look right, the deploy succeeded despite the evaluator's death.

### Prevention (requires server-patch)

1. In the L2 escalation path in `src/runner/main.py` (around L494–L500):
   skip self-diagnose spawn when the failed job satisfies all of
   (a) `kind == '_evaluate'`,
   (b) `error_message` starts with `Command failed with exit code 143`,
   (c) the parent job's skill is `server-deploy` (or any skill whose
   post-hook triggers a runner restart).
2. In `server-deploy`: delay the detached restart until after the
   acceptance evaluator has drained, or run the deploy's restart in a
   process group not shared with in-flight child evaluators. The clean
   fix is to make `_evaluate` for `server-deploy` synchronous (run before
   the restart schedule fires) rather than a post-hoc child.
3. Longer-term: `_evaluate` for `server-deploy` is nearly redundant with
   the pytest gate that `server-deploy` itself runs. Consider skipping
   `_evaluate` when the parent skill already declared verified success in
   its summary.

_First occurrence 2026-07-13: job `1719a807` (_evaluate for parent
`a07f46d7`, task "Deploy server"). Parent completed at 18:29:20; evaluator
started same second, died 8s later at 18:29:28 — the runner's own
scheduled restart landed inside the evaluator's session._

**Variant seen 2026-08-15 (`self-diagnose` for skill `server-deploy`)**:
the same SIGTERM wave can also kill (a) the `server-deploy` job **itself**
and (b) any escalation child spawned by its "failed" status. Job
`2ccbb3c2` (server_deploy, dispatched by deploy-director `d6025510`)
completed every operational step through step 4 (learnings published,
`3b7bbc9..5bba05c` fast-forward pulled, `pipenv sync --dev` clean, `pytest
-q` 1104 passed / 1 skipped, schedules seeded, web+bot kickstarted,
`curl /health` = 200, detached runner-restart scheduled). ~20s later
the `nohup sleep 20 && launchctl kickstart -k …runner` fired, SIGTERM'd
the runner's own process group, and the still-writing summary turn died
with exit 143. Startup reconciliation marked `2ccbb3c2` failed AND spawned
escalation child `e394853d` (auto-retry of server-deploy). The new runner
had barely started that child (7s of audit-log activity) when it too was
marked failed / `orphaned` — startup reconciliation of the SAME restart
sweep, or it was still mid-init when reconciliation ran. Event trigger
then fires self-diagnose for skill `server-deploy` seeing 2 "failed" jobs
in <2 min. **Both failures are spurious**: deploy succeeded, HEAD matches
origin/main, all services PID-alive, health=200. Escalation retry is
wasted work (would have no-op'd since HEAD is already at the target).

Verification for this variant:

```bash
cd "/Users/alfredbot.ai.butler/Library/Application Support/ai-server" \
  && git log --oneline -3 && curl -sf http://localhost:8080/health \
  && launchctl list | grep 'com.assistant.\(runner\|web\|bot\)'
```

If HEAD matches the range the deploy-director said should be deployed,
health returns 200, and all three services show a PID, close the
diagnose with no action.

**Additional prevention** (beyond the three above): mark
`server-deploy`-produced exit-143 failures with a distinct
`error_category` (e.g. `deploy_restart_sigterm`) so reconciliation does
NOT auto-spawn an escalation retry for them. The retry cannot succeed
(HEAD is already at target) and only adds to the false-positive count
that triggers self-diagnose.

**Repeat occurrence 2026-08-17** (self-diagnose `05772d5c`): identical
signature — server_deploy `3b80c02a` (deploy-director `b0a7915f`, docs-only
range `0a376a6..e1c30b7`) completed every step (learnings published, ff
pull to e1c30b7, `pipenv sync --dev` clean, `pytest -q` 1104 passed,
schedules seeded, web+bot kickstarted, `curl /health` = 200, detached
runner-restart scheduled). ~20s later the SIGTERM wave killed the parent
mid-summary (exit 143) AND the escalation child `8b414346` was marked
`orphaned` before it could do anything meaningful. Post-state matches all
"deploy actually succeeded" conditions: HEAD=`e1c30b7`=`origin/main`,
web=200, runner/web/bot PIDs 23012/22979/22981. No action taken.
Prevention items (1)–(3) above and the `deploy_restart_sigterm`
error_category proposal remain unimplemented — this is now the **third**
recorded occurrence (2026-07-13 `_evaluate` variant, 2026-08-15 variant,
2026-08-17). Prevention work should be prioritized: every occurrence
burns ~30–60k tokens on a spurious self-diagnose session.

**Fourth occurrence 2026-12-02 — `alpha-governor` variant WITH orphan
subprocess wrinkle** (self-diagnose `713a48c6`): server-deploy
`b8a7bc12` (deploy-director `ba8e3846`) completed at 16:46:01. ~1m46s
later the detached restart fired. The idle-queue had meanwhile enqueued
alpha-governor `747c00f3` which started at 16:47:47 and died 2s later
with exit 143 (zero real work). Reconciliation then auto-spawned
escalation child `4b6e54bb` (effort=high) AND the idle-queue
independently enqueued another alpha-governor `b4e9871e` (effort=medium)
after the second runner restart finished — two alpha-governors on
separate workspace clones of atlas, duplicating the same duties. DB
marked `4b6e54bb` failed via startup reconciliation, BUT its underlying
claude CLI subprocess (PID 14894) was NOT killed and kept running
orphaned (reparented to launchd after its runner parent died) — 51 KB
of audit log, 6.7% CPU, actively dispatching and writing LEDGER against
its own workspace. Second observed race: both governors would have
collided on git push to atlas master, and the psql double-dispatch
guard in duty-1 could race between them. **Action taken**: `kill -TERM
14894` to retire the orphan (DB already said `failed`, workspace kept
for debugging), left `b4e9871e` to complete normally. No skill defect.

**New wrinkle to add to the prevention list**: startup reconciliation
marks orphan jobs `failed` but does not kill the still-running claude
subprocess. For skills that write to shared state (alpha-governor
governs a single `evaluation/LEDGER.md`), an orphan survivor is not a
state desync — it's an active second writer. (4) Reconciliation should
best-effort `kill -TERM` any process whose argv contains the job's
UUID before flipping the DB row to failed. The subprocess PID isn't in
the DB; `pgrep -f '<job-uuid>'` suffices. This is now the **fourth**
recorded occurrence and the first to produce a confirmed concurrent
double-writer — prevention is overdue.

---

## Symptom: self-diagnose fires for Telegram handler with error "boom"

**Diagnostic**: incoming self-diagnose job description looks like
`Telegram handler 'handler' failed twice. Error: boom` — the handler name is
literally the identifier `handler` and the error is literally `boom`.

**Root cause (FIXED 2026-07-28)**: `tests/test_telegram_commands.py::TestErrorSafeDecorator::test_exception_retries_then_replies`
was exercising the real `_error_safe` decorator without mocking
`enqueue_job`. The Level-3 branch of `_error_safe` calls
`enqueue_job("Self-diagnose: Telegram handler 'handler' failed twice. Error: boom", kind="self-diagnose", …)`
against the production Postgres `jobs` table, spawning a real self-diagnose
session for every test run. Five zombie rows had accumulated (see
`SELECT id, kind, description FROM jobs WHERE description ILIKE '%handler%boom%'`).
Not a production bot failure — a test-suite leak into production state.

**Fix**: patched `enqueue_job` in that test (commit landing 2026-07-28). Test
now asserts the mock was awaited with `kind="self-diagnose"` instead of
performing the real insertion. All 18 tests in the module still pass.

**Verify no relapse**:
1. `psql assistant -c "SELECT COUNT(*) FROM jobs WHERE description ILIKE '%handler%boom%' AND created_at > NOW() - INTERVAL '1 day';"` after each pytest run — must be 0.
2. If a fresh row appears, grep for `enqueue_job` calls introduced into `tests/` without mocks.
3. `tail volumes/logs/bot.err.log` — should still show only 200 OK responses (real bot health is unrelated).

**Historical note**: earlier revision of this entry hypothesised "human
manually invoked self-diagnose with a synthetic payload" — that was wrong.
The trigger was always the test suite itself. When self-diagnose lands on
a synthetic string, always check `tests/` for real DB calls first.

---

## Symptom: self-diagnose fires "project <slug> unhealthy 20+ min" but the project is actually up

### Root cause (diagnosed 2026-08-15, job `11028b1d`)

`projects.last_healthy_at` is only ever updated by `scripts/healthcheck-all.sh`
running on its 5-min launchd timer (`com.assistant.healthcheck-all`,
`StartInterval=300`). **launchd's `StartInterval` does NOT fire while the Mac
is asleep** — the run is skipped, not queued, and the next fire happens on the
next 5-min boundary after wake. So any sleep > 20 min makes every project look
"unhealthy" to the event trigger, even though nothing is wrong.

Signal that this is the cause (not a real outage):
- `last_healthy_at` is stale by the same amount for **every** project (they
  share the healthcheck run; a real outage hits one project at a time).
- `tail volumes/logs/healthcheck.out.log` shows a gap in the periodic
  `checked=N healthy=N failed=0` lines matching the sleep window.
- `pmset -g log | grep -E 'Sleep|Wake' | tail -20` shows a wake event just
  before now — the trigger fired on the first evaluation after wake, before
  the next scheduled healthcheck run.
- The project's own process is up (`launchctl list | grep <slug>` shows a live
  PID, `ps -p <pid> -o etime` shows uptime crossing the "outage"), and the
  healthcheck probe passes now (`curl -sf http://localhost:<port>/`).
- No entries for the project in `volumes/logs/healthcheck.log` — that file
  only gets FAIL lines when the probe actually fails.

### Diagnostics

```bash
# All projects stale by ~identical amounts = system-wide, not per-project
psql assistant -c "SELECT slug, NOW() - last_healthy_at AS stale FROM projects ORDER BY slug;"
# Gap in periodic runs = launchd didn't fire
tail -20 "$PROJECT_ROOT/volumes/logs/healthcheck.out.log"
# Sleep/wake events framing the gap
pmset -g log 2>/dev/null | grep -E "Sleep|Wake|sessionTerminated" | tail -20
# Project process actually up
launchctl list | grep com.assistant.project.<slug>
curl -sf -o /dev/null -w "HTTP %{http_code}\n" http://localhost:<port>/
```

### Fix (auto-applicable — very low risk)

Just re-fire the healthcheck; there is nothing to fix in the project or the
script. `last_healthy_at` refreshes within seconds and the false-positive
condition clears.

```bash
launchctl kickstart -k gui/$(id -u)/com.assistant.healthcheck-all
sleep 5
psql assistant -c "SELECT slug, NOW() - last_healthy_at AS stale FROM projects ORDER BY slug;"
```

**Do NOT** treat this as an outage: don't restart the project, don't touch
`atlas-redeploy`, don't dispatch `app-patch`. The single kick is the whole fix.

### Follow-up ideas (not applied yet — deliberate, low value)

- Make `healthcheck-all` also register a `RunAtLoad` or wake trigger so the
  first post-wake run happens immediately. Trade-off: adds one extra run per
  service load and per wake; only worth it if false positives become noisy.
- Have the self-diagnose event rule also check "did healthcheck-all run in the
  last 10 min?" before firing — suppresses the whole class. Trade-off:
  couples the trigger to launchd log parsing.

For now, the false positive is rare enough (only when sleep >20 min AND the
trigger evaluates before the first post-wake healthcheck) that documenting
the fast-recognition pattern here is enough.

---

## Symptom: cloudflared tunnel shows "tls: internal error" connecting to Caddy

**Root cause**: Caddy's `tls internal` generates self-signed certs via a local CA. The root cert can't be installed into the macOS trust store without `sudo`, so TLS handshakes fail even with `noTLSVerify: true` in cloudflared config (the error is server-side, not client-side).

**Fix**: Use HTTP between cloudflared and Caddy. The tunnel itself is encrypted end-to-end; the localhost hop doesn't need TLS.

1. Caddyfile and per-project snippets use `http://` prefix (e.g., `http://bingo.chrispiserchia.com`)
2. cloudflared config points to `http://localhost:80` instead of `https://localhost:443`
3. Remove `tls internal` from all Caddy site blocks

**Prevention**: The `setup-caddy.sh` and `register-project.sh` scripts generate `http://` prefixed configs by default.

---

## Symptom: cloudflared system service starts but tunnel has no active connections

**Diagnostic**:
```bash
cloudflared tunnel info ai-server    # "no active connection"
tail -20 /Library/Logs/com.cloudflare.cloudflared.err.log
```

**Common causes**:

1. **Config not at `/etc/cloudflared/`**: The system service runs as root and looks for config at `/etc/cloudflared/config.yml`, not `~/.cloudflared/`. Fix: `sudo cp ~/.cloudflared/config.yml /etc/cloudflared/`
2. **Credentials file not copied**: Also copy the `<tunnel-uuid>.json` file to `/etc/cloudflared/`.
3. **Plist missing `tunnel run` arguments**: The default `cloudflared service install` plist just runs `cloudflared` with no subcommand. It needs `tunnel` and `run` arguments. Fix: `sudo sed -i.bak 's|</array>|<string>tunnel</string><string>run</string></array>|' /Library/LaunchDaemons/com.cloudflare.cloudflared.plist`
4. **Service not started**: Use `sudo launchctl bootstrap system /Library/LaunchDaemons/com.cloudflare.cloudflared.plist` (not the old `launchctl load`).

---

## Symptom: Project launchd service can't find Python modules (`ModuleNotFoundError`)

**Diagnostic**: `tail volumes/logs/project.<slug>.err.log` shows `ModuleNotFoundError: No module named 'flask'` (or similar).

**Root cause**: launchd runs with a minimal PATH. If Python packages were installed via pyenv, the launchd plist needs both `PYENV_ROOT` and pyenv shims in PATH. Using `bash -lc` alone isn't sufficient because bash login shells may not load pyenv's zsh-specific init.

**Fix**: Use the full path to the pyenv python binary in the manifest's `start_command`:
```yaml
start_command: "/Users/<user>/.pyenv/versions/3.12.13/bin/python3 server.py"
```

Or set both env vars in the launchd plist:
```xml
<key>PATH</key>
<string>/Users/<user>/.pyenv/shims:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
<key>PYENV_ROOT</key>
<string>/Users/<user>/.pyenv</string>
```

---

## Symptom: atlas redeploy reports "diverged" / ff-only pull refused in projects/atlas

### Diagnostic
```bash
ATLAS="$HOME/Library/Application Support/ai-server/projects/atlas"
git -C "$ATLAS" status --short && git -C "$ATLAS" remote -v
git -C "$ATLAS" fetch origin
git -C "$ATLAS" log --oneline origin/master..HEAD   # runtime-only commits (the violation)
git -C "$ATLAS" log --oneline HEAD..origin/master   # undeployed dev commits
```

### Root cause
A commit was born in the runtime clone instead of a development clone. The runtime clone
is a pull-only deploy target; any commit made there (hotfix, migration rename, "quick fix
on the Mini") permanently blocks ff-only pulls. First occurrence 2026-07-09: a dbmate
migration-collision repair was committed on the Mini with the host git identity while the
dev repo got its own equivalent commit — same content, different SHAs. Also check
`remote -v`: origin must be `https://github.com/Piserchia/atlas.git` (GitHub-canonical
since 2026-07-31; before that it was the local dev-repo path — a local-path origin is now
itself a misconfiguration).

### Fix
```bash
git -C "$ATLAS" branch backup-$(date +%F)            # preserve, never destroy evidence
git -C "$ATLAS" remote set-url origin https://github.com/Piserchia/atlas.git   # if wrong
git -C "$ATLAS" fetch origin
git -C "$ATLAS" reset --hard <last common commit>    # then: /task redeploy atlas
# afterwards: git log master..backup-<date> — if anything unique, cherry-pick into a
# development clone and land it via origin/master (never re-commit here)
```

### Prevention
GitHub-canonical rule (atlas CLAUDE.md §Deployment topology, 2026-07-31): commits are
born in development clones (Mini `~/Documents/repos/atlas` or a laptop), integrate only
through GitHub `origin/master`, and the runtime clone pulls only. Jobs and skills must
never git-commit in projects/atlas; a fix found on the Mini is committed in a dev clone,
pushed, and deployed via atlas-redeploy. The atlas-redeploy skill emits the divergence
evidence automatically.

## Symptom: a skill-triggered job ignores its skill and does unrelated "helpful" work

### Diagnostic

`resolved_skill` on the job is empty/NULL even though the description starts with a
skill name (`atlas-portfolio: …`). The router (`src/runner/router.py`) has no rule for
that prefix, so the job ran as a GENERIC task: full tool set, server directive only,
and the model free-associated the description against whatever context it found.
First occurrence 2026-07-10: `atlas-portfolio: answer or execute the pending
instruction(s)` — a generic session read the atlas dev repo's feature plan, decided
"pending instructions" meant the plan's pending work package, and implemented it
(committing to the dev repo) instead of recording the owner's sale. The commit was
plausible-looking and even passed tsc while hiding a runtime SQL error.

### Fix

Enqueue skill jobs by **kind**, not description-prefix: `POST /api/jobs
{"kind": "atlas_portfolio", "description": "atlas-portfolio: <the instruction>"}`.
`_resolve_skill` maps kind `foo_bar` → skill `foo-bar` deterministically, the SKILL.md
becomes the session's system prompt, and `resolved_skill` is populated for the audit
trail. The atlas web routes for portfolio-chat do this now.

### Prevention

Any new web/gateway trigger for a skill must pass `kind`. The older atlas-chat
description-routed triggers survive on the specificity of their descriptions —
migrate them to `kind` whenever touched. Vague descriptions ("the pending
instruction(s)") are prompt-injection surface for generic sessions: keep the actual
instruction in the description.

## Symptom: chrispiserchia.com landing page shows "Failed to load projects." (public API 502)

### Diagnostic

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://chrispiserchia.com/api/projects/public   # 502
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8080/api/projects/public       # 000 → gateway down
launchctl list | grep -E 'com.assistant.(web|runner|bot)$'   # PID column "-", status 0 → stopped, clean exit
tail "/Users/alfredbot.ai.butler/Library/Application Support/ai-server/volumes/logs/runner.out.log"
# → "shutdown signal received" as the last line, no startup after
```

The landing page's JS fetches `/api/projects/public`; any fetch failure renders the
"Failed to load projects." tile. Caddy serving the static page (200) while `/api/*`
502s means Caddy and the tunnel are fine and only the FastAPI gateway on :8080 is down.

### Root cause

The service plists use `KeepAlive: {SuccessfulExit: false, Crashed: true}` — launchd
only restarts crashes. uvicorn, the runner, and the bot all trap SIGTERM and exit **0**,
so anything that stops them gracefully (`launchctl unload`/`stop`, e.g. a re-run of
`scripts/install-launchd.sh` whose subsequent `load -w` didn't relaunch the jobs)
leaves them down permanently with a clean-looking status. First occurrence 2026-07-13
09:30: an incident-cleanup session re-ran `install-launchd.sh`; all three core services
stopped at 09:30:49 and stayed down ~4.5h until manually kickstarted.

### Fix

```bash
UID_N=$(id -u)
launchctl kickstart gui/$UID_N/com.assistant.web
launchctl kickstart gui/$UID_N/com.assistant.runner
launchctl kickstart gui/$UID_N/com.assistant.bot
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8080/health   # expect 200
```

(Safe synchronously from a dev-machine shell; from **inside** a runner job the runner
kickstart must be detached — see `skills/server-deploy/SKILL.md`.)

### Prevention

After any `install-launchd.sh` run or manual unload/stop, verify with
`launchctl list | grep com.assistant` that web/runner/bot have PIDs, and hit
`http://localhost:8080/health`. Prefer `launchctl kickstart -k` for restarts —
it never leaves the job in the stopped-but-loaded state. The external heartbeat
worker (`ops/heartbeat-worker/`) alerts on `/health` going dark; if you got that
alert plus a "Failed to load projects" page, start here.

## Symptom: a job's audit log shows `guard_denied` events / a session complains a tool call was "denied by hook"

### Diagnostic

```bash
cd "$HOME/Library/Application Support/ai-server"
JOB_ID=<uuid>
grep guard_denied "volumes/audit_log/${JOB_ID}.jsonl" | python3 -m json.tool
```

### Root cause

Working as designed (2026-07-27, INV-17): workspace-tier sessions run under
PreToolUse guard hooks (`src/runner/guards.py`) that deny (a) file writes
outside the per-job workspace clone and (b) dangerous Bash — `sudo`,
`launchctl`, keychain reads, force-push, `killall`/`pkill`, `crontab`,
`ANTHROPIC_API_KEY` injection, and destructive commands referencing protected
roots (live checkouts, `~/.claude`, `~/.ssh`, LaunchAgents). These replaced
the docker container lane and bind even under `bypassPermissions`.

### Fix

Usually none — the denial is the isolation model doing its job, and the
session should adapt (work inside its clone; ship via `git push`). It's a
real defect only when a legitimately in-workspace action was denied
(e.g. an over-broad denylist regex): reproduce with
`pipenv run python -c "from src.runner.guards import bash_violation; ..."`,
fix the predicate in `src/runner/guards.py`, and extend
`tests/test_guards.py` with the false-positive case.

### Prevention

Keep guard predicates pure and covered by tests — `tests/test_guards.py` is
the enforcement contract for INV-17.

## Symptom: runner down, `launchctl list` shows no PID with last exit 0; queue not draining; web/bot fine

### Diagnostic

```bash
launchctl list | grep com.assistant          # runner: "-  0  com.assistant.runner"
tail -30 "~/Library/Application Support/ai-server/volumes/logs/runner.err.log"
```

Look for `runner subsystem exited unexpectedly — shutting down for restart`
right after `runner starting`. Kickstarting reproduces it within ~1s:
`launchctl kickstart gui/$(id -u)/com.assistant.runner`.

### Cause

Two interacting behaviors (2026-07-30 incident):
1. A **startup crash in a supervised subsystem** — that night, structlog-style
   kwargs on a stdlib logger in `events.py` (`TypeError: Logger._log() got an
   unexpected keyword argument`), fatal the moment `event_loop` started.
2. The supervisor shut the process down but **exited 0**, and the plists use
   `KeepAlive: {SuccessfulExit: false, Crashed: true}` — launchd never
   restarts a successful exit, so the runner stayed down silently (web /health
   stays green; nothing watched runner liveness).

### Fix

Fix the crashing subsystem (deploy the code fix), then
`launchctl kickstart gui/$(id -u)/com.assistant.runner`. Stranded `queued`
job rows whose Redis entries are gone (`redis-cli llen jobs:queue` = 0 while
rows say queued) never run — cancel them with a note.

### Prevention

Both halves are now structural: `main()` exits **1** on the crash path (so
launchd actually restarts a crashed runner), and lint check 13
(`check_logger_style`) bans structlog-kwargs-on-stdlib-logger repo-wide.
Runner liveness is watched twice: web `/health` returns **503 when the
runner heartbeat is stale** (the external dead-man's-switch alerts on
non-200; worker activated 2026-07-30), and `healthcheck-all.sh` adds a
tunnel-independent local layer (2026-07-31): heartbeat stale AND no runner
PID → direct Telegram DM, rate-limited to one per 30 min.

## Symptom: self-diagnose fires "project 'X' unhealthy for 20+ min" but the project is actually up

### Diagnostic

```bash
# 1. Direct probe — do NOT trust projects.last_healthy_at alone
curl -s -o /dev/null -w "%{http_code} in %{time_total}s\n" http://localhost:<port>/<healthcheck_path>

# 2. Check last_healthy_at age vs. current healthcheck cadence
psql assistant -c "SELECT slug, last_healthy_at, NOW() - last_healthy_at AS age FROM projects WHERE slug='<slug>';"

# 3. Confirm process is alive
launchctl list | grep com.assistant.project.<slug>
```

If `/` returns 200 and processes have PIDs but `last_healthy_at` is old, the
event trigger is a **false positive**: `events._check_project_health` fires off
the DB timestamp alone, and `healthcheck-all.sh` (the script that refreshes it)
slipped its 5-min launchd cadence. Common causes of slippage: the Mac was in
low-power/sleep, the machine was under load, or a prior healthcheck-all took
long enough to push the next tick out.

### Root cause

The `_check_project_health` event trigger in `src/runner/events.py` uses
`projects.last_healthy_at` as its sole liveness signal. That timestamp is only
written by `scripts/healthcheck-all.sh` on its 5-min launchd cadence. When the
cadence slips past 20 minutes for any reason — most often macOS power/sleep
throttling on the Mini — the trigger fires even though the project is fine.
Diagnose costs ~1 Opus session and (worse) any auto-remediation would cause
real downtime for nothing.

### Fix

None operationally — verify with the direct curl probe above, append a
recurrence note here, close the diagnose job. Do **not** restart the project;
that would cause the only actual downtime of the incident.

### Prevention (requires server-patch)

1. Gate the event trigger on a fresh **direct probe** inside
   `_check_project_health`: if the project responds 2xx to its healthcheck path
   within a short timeout, skip the diagnose spawn and refresh
   `last_healthy_at` in-line.
2. Alternatively, add a Redis key `healthcheck:last_run` written by
   `healthcheck-all.sh` on each tick; if that key is older than ~10 min, the
   whole freshness signal is untrustworthy and the trigger should back off.
3. Consider raising `caffeinate`/`pmset` guarantees for the healthcheck plist
   or move the probe in-process (runner-side) so it can't be throttled by
   launchd sleep behavior.

_Recurrences: 2026-07-31 00:24Z, 05:11Z; 2026-08-01 (job `dc1046d6`);
2026-08-02 05:32Z (job `a480b1ee`, atlas answered 200 in 18ms, `last_healthy_at`
23s old at diagnosis time); 2026-08-02 later (job `70196d4c`, baseball-bingo
answered `/healthz` 200 in <1ms, `last_healthy_at` age 20m30s at diagnosis —
`healthcheck-all.sh` cadence slipped); 2026-08-02 11:56Z (job `a38ce894`,
atlas answered `/` 200 in 72ms, `last_healthy_at` age 20m22s at diagnosis —
same cadence-slip signature, healthcheck-all last tick 07:35 local, all three
atlas launchd processes healthy with PIDs); 2026-08-02 ~13:13Z (job
`81efdc40`, baseball-bingo answered `/healthz` 200 in 7ms, `last_healthy_at`
age 21m48s at diagnosis — healthcheck-all last tick 08:51 local, project
PID 71682 healthy); 2026-08-02 ~13:13Z (job `eb3cca84`, atlas answered `/`
200 in 78ms on port 8791, `last_healthy_at` age 21m52s at diagnosis —
`healthcheck.out.log` last write 08:51 local matching the timestamp, all
three atlas launchd processes healthy with PIDs 24233/81428/81432); 2026-08-02
~14:51Z (job `0e350c5b`, baseball-bingo answered `/healthz` 200 in 5.8ms,
`last_healthy_at` age 34m31s at diagnosis — `healthcheck.out.log` last write
10:16 local matching the DB timestamp, project PID 71682 healthy); 2026-08-02
~14:51Z (job `7a6b6f32`, atlas answered `/` 200 in 60ms on port 8791,
`last_healthy_at` age 34m23s at diagnosis — `healthcheck.out.log` last tick
14:16Z (35 min stale, cadence had paused), all three atlas launchd processes
healthy with PIDs 24233/81428/81432; healthcheck-all kickstarted inline and
resumed at 14:51Z); 2026-08-02 ~16:18Z (job `386fd41d`, baseball-bingo
answered `/healthz` 200 in 5.8ms, `last_healthy_at` age 20m42s at diagnosis
— healthcheck-all last tick 15:57:54Z (exactly 20-min slip past the 5-min
cadence), project PID 71682 healthy; healthcheck-all kickstarted inline and
resumed at 16:18:53Z); 2026-08-02 ~16:18Z (job `32dd1e8c`, atlas answered
`/` 200 in 79ms on port 8791, `last_healthy_at` age 20m40s at diagnosis —
same 15:57:54Z last tick as the concurrent baseball-bingo diagnose, all
three atlas launchd processes healthy with PIDs 24233/81428/81432;
healthcheck-all kickstarted inline (shared with concurrent diagnose) and
resumed at 16:19:12Z); 2026-08-02 ~17:10Z (job `93497f75`, atlas answered
`/` 200 in 69ms on port 8791, `last_healthy_at` age 36m03s at diagnosis —
`healthcheck.out.log` last tick 16:34:17Z matching the DB timestamp exactly
(36-min slip past the 5-min cadence, i.e. six missed ticks in a row), all
three atlas launchd processes healthy with PIDs 24233/81428/81432;
healthcheck-all kickstarted inline and resumed at 17:10:33Z); 2026-08-02
~17:10Z (job `db910324`, baseball-bingo answered `/healthz` 200 in 8.4ms,
`last_healthy_at` age 35m58s at diagnosis — same 16:34:17Z last tick as the
concurrent atlas diagnose above (the 5-min cadence had missed six ticks in a
row), project PID 71682 healthy; healthcheck-all kickstart shared with the
concurrent atlas diagnose and resumed at 17:10:33Z / 17:10:44Z); 2026-08-02
~17:57Z (job `a34e2db8`, atlas answered `/` 200 in 88ms on port 8791,
`last_healthy_at` age 21m04s at diagnosis — `healthcheck.out.log` last tick
17:35:54Z matching the DB timestamp exactly (21-min slip past the 5-min
cadence, i.e. four missed ticks in a row), all three atlas launchd processes
healthy with PIDs 24233/81428/81432; healthcheck-all kickstarted inline and
resumed at 17:57:09Z); 2026-08-02 ~17:58Z (job `67d9a2bc`, baseball-bingo
answered `/healthz` 200 in <10ms, `/` and `/static/app.js` both 200 as well,
`last_healthy_at` age ~20m43s at diagnosis — `healthcheck.out.log` last tick
17:35:54Z matching the DB timestamp exactly (same 21-min slip / four missed
ticks signature), project PID 71682 healthy; healthcheck-all had already
self-resumed at 17:57:09Z by the time the diagnose ran — no inline kickstart
needed. Notable: this fires at the same cadence as the concurrent atlas
diagnose in the entry immediately above; both projects share one healthcheck
cadence, so every slip pings the diagnose skill twice); 2026-08-02 ~20:11Z
(job `e38f595c`, atlas answered `/` 200 in 67ms on port 8791,
`last_healthy_at` age 33m19s at diagnosis — `healthcheck.out.log` last tick
19:37:42Z (six missed 5-min ticks in a row), all three atlas launchd
processes healthy with PIDs 24233/81428/81432; healthcheck-all kickstarted
inline and resumed at 20:11:21Z, atlas `last_healthy_at` refreshed to 5s
old); 2026-08-02 ~20:11Z (job `018fbae0`, baseball-bingo answered `/healthz`
200 in 7.6ms and `/` 200 in 3.7ms on port 8790, `last_healthy_at` age
33m30s at diagnosis — same 19:37:42Z last tick as the concurrent atlas
diagnose immediately above (six missed 5-min ticks in a row), project PID
71682 healthy; healthcheck-all kickstart shared with the atlas diagnose,
cadence resumed at 20:11:41Z — reinforcing that every cadence slip pings
both projects' diagnose skills simultaneously); 2026-08-02 ~20:57Z (job
`663d66ab`, baseball-bingo answered `/healthz` 200 in 4.7ms and `/` 200
in 4.1ms on port 8790, `last_healthy_at` age 20m27s at diagnosis —
`healthcheck.out.log` last tick 20:36:51Z matching the DB timestamp
exactly (20-min slip / four missed 5-min ticks in a row), project PID
71682 healthy; healthcheck-all kickstarted inline via
`gui/$(id -u)/com.assistant.healthcheck-all` and resumed at 20:57:41Z,
baseball-bingo `last_healthy_at` refreshed to 3s old — note the launchd
label is `com.assistant.healthcheck-all` not `com.assistant.healthcheck`);
2026-08-02 ~20:57Z (job `45e2dc1b`, atlas twin of the baseball-bingo
diagnose immediately above — atlas answered `/` 200 in 62ms on port
8791, `last_healthy_at` age 20m29s at diagnosis — same 20:36:51Z last
tick / four missed 5-min ticks signature, all three atlas launchd
processes healthy with PIDs 24233/81428/81432; healthcheck-all kickstart
shared with the concurrent baseball-bingo diagnose, atlas
`last_healthy_at` refreshed to 2s old at 20:57:56Z — twentieth
recurrence and the ninth in the last ~24h, still a twin-fires-per-slip);
2026-08-02 ~21:36Z (job `8a7afcaf`, atlas answered `/` 200 in 22ms on
port 8791, `last_healthy_at` age was stale then refreshed to 9s old by
the time diagnosis ran — `healthcheck.out.log` gap 21:13:06Z → 21:36:51Z
(23-min slip past the 5-min cadence, i.e. four missed 5-min ticks in a
row), all three atlas launchd processes healthy with PIDs
24233/81428/81432; healthcheck-all had already self-resumed at 21:36:51Z
before the diagnose ran — no inline kickstart needed. Twenty-first
recurrence); 2026-08-02 ~21:36Z (job `84d10de1`, baseball-bingo twin of
the atlas diagnose immediately above — baseball-bingo answered
`/healthz` 200 in 1.4ms and `/` 200 in 4.0ms on port 8790,
`last_healthy_at` age 23m45s at diagnosis fire, refreshed to 13s old by
the time the direct probe ran — same 21:13:06Z → 21:36:51Z gap / four
missed 5-min ticks signature as the concurrent atlas diagnose, project
PID 71682 healthy; healthcheck-all self-resumed 4s AFTER the diagnose
fired (21:36:47Z fire → 21:36:51Z tick), no inline kickstart needed.
Twenty-second recurrence — twin-fires-per-slip pattern continues, both
projects share one cadence so every slip pings the diagnose skill
twice); 2026-08-02 ~22:17Z (job `4a4e86d8`, atlas answered `/` 200 in
9ms on port 8791, `last_healthy_at` age 3s at diagnosis — refreshed to
current by the time direct probe ran; `healthcheck.out.log` gap
21:56:59Z → 22:17:35Z (20-min slip / four missed 5-min ticks in a row),
all three atlas launchd processes healthy with PIDs
24233/81428/81432; healthcheck-all had already self-resumed at
22:17:35Z before diagnosis ran — no inline kickstart needed. Twenty-third
recurrence — atlas-only fire this time, no concurrent baseball-bingo
twin observed); 2026-08-02 ~22:18Z (job `d0c9f6de`, baseball-bingo
twin of the atlas diagnose immediately above that was reported as
"atlas-only" — the twin *was* enqueued but its diagnose skill loaded a
moment later. baseball-bingo answered `/healthz` 200 in 0.9ms and `/`
200 in 4.2ms on port 8790, `last_healthy_at` age 3s at diagnosis time —
same 21:56:59Z → 22:17:35Z gap / four missed 5-min ticks signature as
the concurrent atlas diagnose above, project PID 71682 healthy;
healthcheck-all had already self-resumed at 22:17:35Z, no inline
kickstart needed. Twenty-fourth recurrence — twin-fires-per-slip pattern
DID hold this slip; the atlas entry's "atlas-only" note above was
written before this baseball-bingo diagnose reported in); 2026-08-02
~23:39Z (job `16b3576e`, baseball-bingo answered `/healthz` 200 in
12.2ms and `/` 200 in 3.2ms on port 8790, `last_healthy_at` age
20m53s at diagnosis — `healthcheck.out.log` gap 23:18:06Z →
23:39:14Z (21-min slip past the 5-min cadence, i.e. four missed
5-min ticks in a row), project PID 71682 healthy; healthcheck-all
kickstarted inline via `gui/$(id -u)/com.assistant.healthcheck-all`
and resumed at 23:39:14Z, both baseball-bingo and atlas
`last_healthy_at` refreshed to ~8s old. Twenty-fifth recurrence —
this fire was baseball-bingo-only in the dispatch window; no
concurrent atlas twin observed this slip); 2026-08-02 ~23:38Z (job
`4d1f4963`, atlas answered `/` 200 in 63ms on port 8791,
`last_healthy_at` age 74s at diagnosis — same 23:18:06Z → 23:39:14Z
cadence-slip signature as the baseball-bingo entry immediately above,
all three atlas launchd processes healthy with PIDs
24233/81428/81432 and `state = running`; healthcheck-all self-resumed
at 23:39:14Z ~31s AFTER this diagnose was enqueued. **The prior entry
above claimed "no concurrent atlas twin observed"; this IS that
twin** — the trigger dispatch window straddled the slip so atlas fired
32s later. Twenty-sixth recurrence); 2026-08-03 ~00:21Z (job
`f74b7415`, baseball-bingo answered `/healthz` 200 in 8.5ms and `/`
200 in 3.1ms on port 8790, `last_healthy_at` age 21m43s at diagnosis
— `healthcheck.out.log` last tick 23:59:21Z (21-min slip past the
5-min cadence, i.e. four missed 5-min ticks in a row), project PID
71682 healthy; healthcheck-all kickstarted inline via
`gui/$(id -u)/com.assistant.healthcheck-all` and resumed at
00:21:19Z, baseball-bingo `last_healthy_at` refreshed to 3s old.
Twenty-seventh recurrence — baseball-bingo-only in the dispatch
window; no concurrent atlas diagnose was enqueued for this slip);
2026-08-03 ~00:20Z (job `9fc8f94a`, atlas twin of the baseball-bingo
diagnose immediately above that was reported as "baseball-bingo-only"
— the atlas twin *was* enqueued; its diagnose loaded a moment later.
Atlas answered `/` 200 in 72ms on port 8791, `last_healthy_at` age
21m32s at diagnosis — same 23:59:21Z last tick / four missed 5-min
ticks signature as the concurrent baseball-bingo diagnose above, all
three atlas launchd processes healthy with PIDs 24233/81428/81432
and `state = running`; healthcheck-all had already been kickstarted
by the concurrent baseball-bingo diagnose so no second kickstart was
needed, atlas `last_healthy_at` refreshed to 2s old at 00:21:22Z.
Twenty-eighth recurrence — the prior "baseball-bingo-only" note above
was written before this atlas diagnose reported in; twin-fires-per-slip
pattern still holds); 2026-08-03 ~02:14Z (job `5356ea20`, atlas answered
`/` 200 in 37ms on port 8791, `last_healthy_at` age 17s at diagnosis —
refreshed to current by the time direct probe ran; `healthcheck.out.log`
gap 01:52:33Z → 02:13:26Z (21-min slip past the 5-min cadence, i.e.
four missed 5-min ticks in a row), all three atlas launchd processes
healthy with PIDs 24233/81428/81432; healthcheck-all had already
self-resumed at 02:13:26Z before diagnosis ran — no inline kickstart
needed. Twenty-ninth recurrence — atlas-only fire in the dispatch
window at diagnosis time; no concurrent baseball-bingo twin observed);
2026-08-03 ~02:33Z (job `617fca69`, atlas answered `/` 200 in 63ms on
port 8791, `last_healthy_at` age 84s at diagnosis — refreshed to
current by the time direct probe ran; `healthcheck.out.log` gap
01:52:33Z → 02:13:26Z → 02:33:48Z (two consecutive slips: first a
21-min gap / four missed 5-min ticks, second a 20-min gap / four
missed 5-min ticks), all three atlas launchd processes healthy with
PIDs 24233/81428/81432; healthcheck-all had already self-resumed at
02:33:48Z (7s AFTER this diagnose was enqueued at 02:33:41Z) — no
inline kickstart needed. Thirtieth recurrence — atlas-only fire in the
dispatch window at diagnosis time; no concurrent baseball-bingo twin
observed for this slip); 2026-08-03 ~02:33Z (job `a6ab792e`,
baseball-bingo answered `/healthz` 200 on port 8790, `last_healthy_at`
age 90s at diagnosis time (02:33:48Z stamp vs 02:35:18Z probe) —
**this IS the concurrent baseball-bingo twin of atlas job `617fca69`
above**; both diagnoses enqueued at 02:33:41Z, but this baseball-bingo
diagnose loaded later so the entry immediately above (Thirtieth
recurrence) was written before this twin reported in and its
"atlas-only fire ... no concurrent baseball-bingo twin observed" note
was premature. Project PID 71686 up 4 days without restart, uvicorn
process healthy; historical anyio `TaskHandle` ImportError in
`project.baseball-bingo.err.log` is from PID 3619 pre-restart 2026-07-30
and no longer relevant. healthcheck-all kickstarted inline via
`gui/$(id -u)/com.assistant.healthcheck-all` (baseball-bingo
`last_healthy_at` refreshed to 3s old at 02:36:31Z). Thirty-first
recurrence — twin-fires-per-slip pattern still holds); 2026-08-03
~03:27Z (job `29089bda`, atlas answered `/` 200 in 33ms on port
8791, `last_healthy_at` age 16s at diagnosis — refreshed to current
by the time direct probe ran; `healthcheck.out.log` gap 03:06:43Z →
03:26:53Z (20-min slip past the 5-min cadence, i.e. four missed
5-min ticks in a row), all three atlas launchd processes healthy
with PIDs 24233/81428/81432; healthcheck-all had already
self-resumed at 03:26:53Z before diagnosis ran — no inline
kickstart needed. Thirty-second recurrence — atlas-only fire in
the dispatch window at diagnosis time; no concurrent baseball-bingo
twin observed); 2026-08-03 ~03:26Z (job `f5728984`, baseball-bingo
twin of the atlas diagnose immediately above that was reported as
"atlas-only" — the twin *was* enqueued (11ms earlier at 03:26:50.28Z
vs atlas 03:26:50.29Z), its diagnose skill just loaded a moment
later. baseball-bingo answered `/healthz` 200 in 1.3ms and `/` 200
in 3.6ms on port 8790, `last_healthy_at` age 11s at diagnosis —
refreshed to current by the time direct probe ran; same 03:06:43Z →
03:26:53Z gap / four missed 5-min ticks signature as the concurrent
atlas diagnose above, project PID 71682 healthy; healthcheck-all
had already self-resumed at 03:26:53Z, no inline kickstart needed.
Thirty-third recurrence — the atlas entry's "atlas-only" note above
was written before this baseball-bingo diagnose reported in;
twin-fires-per-slip pattern still holds); 2026-08-03 ~05:28Z (job
`bcedfdd5`, baseball-bingo answered `/healthz` 200 in 1.8ms and `/`
200 in 6.9ms on port 8790, `last_healthy_at` age 84s at diagnosis —
refreshed to current by the time direct probe ran; `healthcheck.out.log`
gap 03:57:12Z → 05:07:09Z (70-min slip past the 5-min cadence, i.e.
**thirteen** missed 5-min ticks in a row — longest slip observed so
far), then another 20-min gap 05:07:09Z → 05:27:58Z (four more missed
ticks), project PID 71682 healthy; healthcheck-all self-resumed at
05:27:58Z before diagnosis ran — no inline kickstart needed.
Thirty-fourth recurrence — baseball-bingo-only fire in the dispatch
window at diagnosis time; no concurrent atlas diagnose observed for
this slip. Notable: the 70-min gap is roughly double the previous
longest (~36 min); the `events.py` live-probe gate spec at the bottom
of this section is still un-landed).
2026-08-03 ~04:32Z (job `aa522b99`, atlas answered `/` 200 in 48ms
on port 8791, `last_healthy_at` age 2m49s at diagnosis — refreshed
to current by the time direct probe ran; `healthcheck.out.log` gap
03:57:12Z → 05:07:09Z (**70-min slip, thirteen missed 5-min ticks
in a row — ties the prior longest slip observed one hour earlier**)
then another 20-min gap 05:07:09Z → 05:27:58Z, all three atlas
launchd processes healthy with PIDs 24233/81428/81432;
healthcheck-all had already self-resumed at 05:27:58Z (~55 min
AFTER this diagnose was enqueued at 04:32:56Z, which explains why
`last_healthy_at` was already fresh by the time the diagnose skill
actually loaded). Thirty-fifth recurrence — atlas-only fire in the
dispatch window at diagnosis time; no concurrent baseball-bingo
twin observed. Notable: second 70-min slip in ~1h, likely macOS
sleep/power throttling on the Mini through the early-morning
window; still the same signature, still no prevention patch landed).
2026-08-03 ~05:27Z (job `bdc87c02`, atlas answered `/` 200 in
47ms on port 8791, `last_healthy_at` age 4m17s at diagnosis —
already refreshed to fresh by the time the diagnose skill loaded;
`healthcheck.out.log` gap 03:57:12Z → 05:07:09Z (70-min slip /
thirteen missed 5-min ticks in a row) followed by 05:07:09Z →
05:27:58Z (20-min slip / four missed ticks), all three atlas
launchd processes healthy with PIDs 24233/81428/81432;
healthcheck-all self-resumed at 05:27:58Z (~23s AFTER this
diagnose was enqueued at 05:27:35Z) — no inline kickstart needed.
Thirty-sixth recurrence — this fired concurrently with the
baseball-bingo twin `3ea71a39` (same 05:27:35Z enqueue
timestamp), so the twin-fires-per-slip pattern still holds; both
projects share one cadence and every slip pings both diagnose
skills. Notable: back-to-back 70-min slips in the early-morning
Mini window are becoming the norm rather than the exception —
`events.py` live-probe gate is still un-landed.
2026-08-03 ~05:33Z (job `7a648d7b`, baseball-bingo answered `/healthz`
200 in 1.4ms and `/` 200 in 5.5ms on port 8790, `last_healthy_at` age
39s at diagnosis — already refreshed by the time the diagnose loaded;
same 03:57:12Z → 05:07:09Z 70-min slip / thirteen missed 5-min ticks
signature as the thirty-fifth/thirty-sixth recurrences immediately
above (queue-latency victim: enqueued 05:06:49Z, started 05:33:19Z
— 27 min queued behind the earlier diagnose burst), project PID
71682 healthy (launchd shows last exit `-15` from a prior SIGTERM,
not current). healthcheck-all had already self-resumed at 05:27:58Z
then 05:33:00Z before the diagnose ran — no inline kickstart needed.
Thirty-seventh recurrence — concurrent atlas twin `9fa3a72c` still
queued behind the earlier burst confirms twin-fires-per-slip. Notable:
queue-latency amplification is now a distinct failure mode of the
false-positive pattern — 5:06Z fire + 5:27Z fire = 4 stale diagnoses
in queue for one underlying slip. The `events.py` live-probe gate
spec at the bottom of this section would zero this out).
2026-08-03 ~05:27Z (job `bdc87c02`, atlas answered `/` 200 on port 8791,
`last_healthy_at` age at diagnosis fire was stale then refreshed to 3s old
after inline kickstart — `healthcheck.out.log` gap 05:07:09Z → 05:27:58Z
(21-min slip / four missed 5-min ticks in a row, still riding the tail of
the 70-min sleep-window slip that produced the thirty-fifth–thirty-seventh
recurrences overnight), all three atlas launchd processes healthy with
PIDs 24233/81428/81432. healthcheck-all kickstarted inline via
`gui/$(id -u)/com.assistant.healthcheck-all` and resumed at 05:37:55Z,
atlas `last_healthy_at` refreshed to 3s old. Thirty-eighth recurrence —
still atlas false positive; `events.py` live-probe gate spec below is
still un-landed and should be prioritized).
2026-08-03 ~06:43Z (job `bfbbaa74`, atlas answered `/` 200 in 74ms on
port 8791, `last_healthy_at` age at diagnosis fire was 35m stale,
refreshed to 2s after inline kickstart — `healthcheck.out.log` last
tick 06:08:09Z (seven missed 5-min ticks in a row: 06:13/18/23/28/33/38/43),
all three atlas launchd processes healthy with PIDs 24233/81428/81432
(same trio as recurrences 35–38, so the atlas main + dash-scheduler +
pm-edge have been continuously up through the whole slip streak).
`healthcheck-all` kickstarted inline via
`gui/$(id -u)/com.assistant.healthcheck-all` and resumed at 06:44:14Z,
both atlas and baseball-bingo `last_healthy_at` refreshed. Thirty-ninth
recurrence — same atlas false-positive shape; `events.py` live-probe
gate spec below still un-landed. Baseball-bingo appears not to have
tripped a diagnose fire this window despite the same DB staleness,
suggesting the 20-min threshold only crossed for one of them at eval time.
2026-08-03 ~06:44Z (job `5d2ec98b`, baseball-bingo — twin of the atlas
thirty-ninth just above; correcting that entry's assumption, baseball-bingo
DID fire a parallel diagnose in the same window, so this is a same-tick
twin-fire from the shared 06:08:09Z → 06:44:14Z healthcheck gap).
Baseball-bingo answered `/healthz` 200 in 9ms, `/` 200 with full HTML,
and `/static/style.css` 200 in 3ms on port 8790 — every code path healthy
including the FileResponse path that originally caught the July 30 startup
anyio ImportError. No kickstart needed — the natural 06:44:14Z tick had
already refreshed `last_healthy_at` to 8s old before the probe ran
(so the diagnose fired against a race window that was already closed by
the atlas-diagnose's inline kickstart one minute earlier). Historical note:
the six `TaskHandle`-from-anyio ImportError bursts in
`project.baseball-bingo.err.log` are ALL from the July 30 23:40 initial
startup (err.log unchanged since; process uptime 3d3h and stable);
`anyio 4.14.2` exports `TaskHandle` correctly at the current interpreter
state. Fortieth recurrence — still `events.py` live-probe gate un-landed;
also worth landing a same-tick dedup so parallel `atlas` + `baseball-bingo`
slips produce one diagnose fire, not two.

2026-08-03 ~09:42Z (job `daa80e8a`, baseball-bingo answered `/healthz`
200 in <1ms internal and 200 via the public tunnel `https://bingo.chrispiserchia.com/healthz`
with `{"status":"ok"}`. `last_healthy_at` age 33m58s at diagnosis —
`healthcheck.out.log` last tick 08:49:17Z → 09:25:51Z was a 36-min slip
(six missed 5-min ticks); the 09:25:51Z tick logged `checked=2 healthy=2`
but its psql UPDATE apparently did not land — DB still showed
09:09:21Z at diagnosis time, so this was actually a compound slip
(missed ticks AND a silent DB update loss on the 09:25 tick).
Project PID 71682 healthy with 3d6h uptime. Manually ran
`bash scripts/healthcheck-all.sh` inline to refresh — both
baseball-bingo and atlas `last_healthy_at` refreshed to <1s old at
09:43:37Z. Forty-first recurrence — `events.py` live-probe gate still
un-landed. New wrinkle: this occurrence adds *silent psql UPDATE loss*
on top of the usual missed-tick pattern; the healthcheck script uses
`psql ... > /dev/null 2>&1` and swallows any error, so a transient
DB blip or lock contention would go unnoticed. Consider surfacing
psql exit status in the summary line as a lightweight companion fix
alongside the events.py gate).

2026-08-03 ~09:42Z (job `3e813db1`, atlas twin of the baseball-bingo
diagnose `daa80e8a` immediately above — both diagnoses were dispatched
by the same event tick and share the exact 08:49:17Z → 09:25:51Z 36-min
healthcheck-all slip + silent psql UPDATE loss on the 09:25:51Z tick.
Atlas answered `/` 200 in 43ms on port 8791, `last_healthy_at` age was
33m20s at the 09:42:17Z fire, still stale on my first DB read at 09:42:41Z
(09:09:21Z stamp — confirming the 09:25:51Z tick's UPDATE never landed),
then refreshed to 34s old at 09:43:36Z when the natural launchd 09:43
tick finally ran successfully (no inline kickstart needed this time —
launchd caught up on its own). All three atlas launchd processes healthy
throughout with PIDs 24233/81428/81432, all state `running`. Forty-second
recurrence — this is the twin the baseball-bingo entry above hinted at
(same tick, same slip signature, same silent UPDATE loss). Notable: the
compound failure mode (missed ticks + silent UPDATE swallow) is now
observed twice back-to-back (41st and 42nd recurrences share it); the
lightweight companion fix — stop `psql ... > /dev/null 2>&1` in
`scripts/healthcheck-all.sh` and surface exit status in the summary —
is worth landing WITH the `events.py` live-probe gate.

2026-08-03 ~10:27Z (job `8b40c8d6`, atlas answered `/` 200 in 85ms on
port 8791, `last_healthy_at` age 21m15s at diagnosis — stamp 10:06:33Z
vs probe 10:27:48Z; `healthcheck.out.log` gap 10:06:33Z → 10:27:59Z
(21-min slip / four missed 5-min ticks in a row), all three atlas
launchd processes healthy with PIDs 24233/81428/81432 and state
`running`; `com.assistant.healthcheck-all` was NOT actively running
(PID `-`) so kickstarted inline via `gui/$(id -u)/com.assistant.healthcheck-all`
and cadence resumed at 10:27:59Z, atlas `last_healthy_at` refreshed to
7s old. Forty-third recurrence — atlas-only fire in the dispatch
window at diagnosis time; no concurrent baseball-bingo twin observed
for this slip. Notable: same missed-tick signature as most prior
recurrences, no silent-UPDATE-loss wrinkle this time. `events.py`
live-probe gate and `healthcheck-all.sh` psql-exit-status surfacing
both still un-landed.)

2026-08-03 ~14:29Z (job `9e0b1a78`, baseball-bingo answered `/healthz`
200 in 6.1ms and `/` 200 in 5.4ms with full HTML on port 8790,
`last_healthy_at` age 21m09s at diagnosis — stamp 14:08:27Z vs probe
14:29:36Z; `healthcheck.out.log` gap 13:47:17Z → 14:08:28Z (21-min slip
/ four missed 5-min ticks in a row), project PID 71682 healthy.
`com.assistant.healthcheck-all` was not actively running (PID `-`) so
kickstarted inline via `gui/$(id -u)/com.assistant.healthcheck-all`;
cadence resumed at 14:29:52Z, both baseball-bingo AND atlas
`last_healthy_at` refreshed to 7s old (one kickstart, both projects
refreshed — reinforcing the shared-cadence pattern). Forty-fourth
recurrence — baseball-bingo-only fire in the dispatch window at
diagnosis time; no concurrent atlas twin observed for this slip.
Notable: same missed-tick signature, no silent-UPDATE-loss wrinkle;
`events.py` live-probe gate and `healthcheck-all.sh` psql-exit-status
surfacing both still un-landed.)

2026-08-03 ~10:27Z (job `132fa29a`, baseball-bingo twin of atlas
job `8b40c8d6` immediately above — same 10:06:33Z → 10:27:59Z gap /
four missed 5-min ticks signature. baseball-bingo answered `/healthz`
200 in 5.8ms and `/` 200 in 4.7ms on port 8790, `last_healthy_at`
age 21m17s at diagnosis (stamp 10:06:33Z vs probe 10:27:47Z), project
PID 71682 healthy; healthcheck-all had already been kickstarted by
the concurrent atlas diagnose at 10:27:59Z so no second kickstart
needed, baseball-bingo `last_healthy_at` refreshed to 4s old.
Forty-fourth recurrence — the atlas entry above was written as
"atlas-only in the dispatch window" but this baseball-bingo twin
loaded moments later; twin-fires-per-slip pattern still holds. Same
false-positive signature; `events.py` live-probe gate still un-landed.)

2026-08-03 ~16:09Z (job `a66fc623`, baseball-bingo answered `/healthz`
200 in 6.2ms and `/` 200 in 6.7ms on port 8790, `last_healthy_at` age
34m11s at diagnosis — stamp 15:35:31Z vs probe 16:09:42Z;
`healthcheck.out.log` gap 15:35:32Z → 16:09:58Z (34-min slip / six
missed 5-min ticks in a row), project PID healthy.
`com.assistant.healthcheck-all` was `state = not running` (idle between
ticks — last exit 0) so kickstarted inline via
`gui/$(id -u)/com.assistant.healthcheck-all`; cadence resumed at
16:09:58Z, both baseball-bingo AND atlas `last_healthy_at` refreshed
to 7s old (shared-cadence pattern once again). Forty-fifth recurrence
— baseball-bingo-only fire in the dispatch window; no concurrent atlas
diagnose observed for this slip. Same missed-tick signature, no
silent-UPDATE-loss wrinkle; `events.py` live-probe gate and
`healthcheck-all.sh` psql-exit-status surfacing both STILL un-landed
after 45 recurrences.)

Also noticed while triaging: the atlas API log shows repeated
`invalid input syntax for type uuid: "AAPL"` errors from
`.next/server/app/api/atlas/{assets,candles}/route.js`. That's a real
pre-existing app bug (a stock ticker being passed where a UUID asset id
is expected) but it's unrelated to healthcheck — the root `/` route
still returns 200 and the launchd services stay up. Track separately if
still current after the next atlas deploy.

2026-08-03 ~11:28Z (job `440b02dd`, baseball-bingo — probed at
11:29:48Z, immediately after enqueue. `/healthz` 200 in 1.2ms and `/`
200 in 5.7ms on port 8790; port listener PID 71686 (child of the bash
launchd wrapper whose PID 71682 shows `LastExitStatus=15` — normal, the
python child outlives the shell). `last_healthy_at` at diagnosis was
11:29:05Z, i.e. 43s old — already fresh by the time this diagnose ran,
so the slip closed on its own between enqueue and pickup. Re-verified
`from anyio._core._tasks import TaskHandle` succeeds cleanly at the
current interpreter, confirming the June-30 `TaskHandle` ImportError
burst in `project.baseball-bingo.err.log` is stale and not the source of
this fire. Forty-fifth recurrence — same false-positive signature;
`events.py:_check_project_health` live-probe gate STILL un-landed.)

2026-08-03 ~11:28Z (job `fc3ab12d`, atlas twin of baseball-bingo job
`440b02dd` immediately above — same event tick (07:28:51 EDT / 11:28:51Z),
same slip signature. Atlas answered `/` 200 in 12ms on port 8791.
`last_healthy_at` at diagnosis was 11:29:05.883Z, 17s old at the first
DB read — the 11:29:06Z healthcheck-all tick had already fired
self-recovered before this diagnose job even picked up (no inline
kickstart needed). Preceding `healthcheck.out.log` gap 11:08:32Z →
11:29:06Z (20-min slip / four missed 5-min ticks). All three atlas
launchd processes healthy with PIDs 24233/81428/81432, state `running`.
Forty-sixth recurrence — twin-fires-per-slip pattern still holds
(45+46 = shared 11:08:32Z → 11:29:06Z slip). Same false-positive
signature; `events.py:_check_project_health` live-probe gate STILL
un-landed. Also re-observed the pre-existing atlas `invalid input
syntax for type uuid: "AAPL"` bug in `assets/candles` API route —
unrelated to healthcheck, root `/` still 200. No app-patch dispatched
from this session — diagnose-only lane.)

2026-08-03 ~11:53Z (job `db9c2625`, baseball-bingo — probed at
11:53:43Z. `/healthz` 200 in 4.0ms and `/` 200 in 4.5ms on port 8790,
project PID 71682 healthy. DB `last_healthy_at` was 2m54s old at
diagnosis (stamp 07:50:47 EDT / 11:50:48Z) — already refreshed by the
natural 11:50:48Z healthcheck-all tick before this diagnose loaded, no
inline kickstart needed. Preceding `healthcheck.out.log` slips this
session: 11:08:32Z → 11:29:06Z (20-min slip / four missed 5-min ticks)
then 11:29:06Z → 11:50:48Z (22-min slip / four missed ticks) — two
back-to-back slips in the same window, the second of which fired this
trigger. Forty-seventh recurrence — baseball-bingo-only fire in the
dispatch window at diagnosis time; no concurrent atlas diagnose observed
for this specific slip (jobs `440b02dd`+`fc3ab12d` were the twin for the
prior 11:08→11:29 slip). Same false-positive signature;
`events.py:_check_project_health` live-probe gate STILL un-landed.)

2026-08-03 ~11:50Z (job `b0efa36e`, baseball-bingo — probed at
11:55:37Z. `/healthz` 200 OK on port 8790, uvicorn PID 71686 (parent
71682) up since 2026-07-30, `state = running`. DB `last_healthy_at`
was 21m43s stale at diagnosis fire (07:50:31 EDT / 11:50:31Z; stamp
was 07:29:06 EDT / 11:29:06Z) — refreshed to 58s old by the natural
11:50:48Z healthcheck-all tick which landed 17s AFTER this diagnose
was enqueued, no inline kickstart needed. `healthcheck.out.log` gap
11:29:06Z → 11:50:48Z (21m42s slip / four missed 5-min ticks); a
fresh 11:55:49Z tick has since fired on cadence. Historical anyio
`TaskHandle` ImportError in `project.baseball-bingo.err.log` last
written Jul 30 23:40 — the read_project_logs stderr dump surfaces
these ancient errors on every diagnose and is misleading; they are
pre-restart PID 3619 and no longer relevant (verified: anyio 4.14.2
in shared venv now exports `TaskHandle` from `_core._tasks`). Forty-eighth
recurrence — baseball-bingo-only fire in the dispatch window at
diagnosis time; no concurrent atlas diagnose queued for this specific
slip. Same false-positive signature; `events.py:_check_project_health`
live-probe gate STILL un-landed after 48 recurrences.)

2026-08-03 ~11:50Z (job `69cb8760`, atlas twin of baseball-bingo job
`b0efa36e` immediately above — same event tick (07:50:31 EDT /
11:50:31Z), same 11:29:06Z → 11:50:48Z slip. Atlas answered `/` 200
in 65ms on port 8791. DB `last_healthy_at` was 3m25s old at diagnosis
(stamp 07:50:47 EDT / 11:50:47Z) — already refreshed by the natural
11:50:48Z healthcheck-all tick which landed 17s AFTER the event
trigger fired, no inline kickstart needed. atlas launchd PIDs
24233/81428/81432 healthy, `state = running`; the `-15` last-exit
codes visible in `launchctl list` are STALE from prior instances and
misleading. This session also observed and cancelled a queued
duplicate atlas diagnose `30bbf10e` stacked behind this running peer
— dedup race: `_should_trigger_project_diagnose` filters
`existing_diagnoses` on `Job.resolved_skill == 'self-diagnose'`, but
queued-but-unresolved duplicates have NULL `resolved_skill` and slip
through, so during back-to-back slips the trigger double-fires per
project. Folded into the server-patch spec below. Re-observed the
pre-existing atlas `invalid input syntax for type uuid: "AAPL"` bug
in `.next/server/app/api/atlas/{assets,candles}/route.js` — unrelated
to this class, root `/` still 200, not addressed here. Forty-ninth
recurrence.

**NEW — prevention patch dispatched**: server-patch job
`5dfebb42-5e0f-4009-be11-1112b9d4b9b2` enqueued at 11:54Z to land
BOTH the live-probe gate in `events.py:_check_project_health` AND
the queued-but-unresolved dedup fix. First landing attempt after 48
diagnose-only fires. If it merges green, this class of false
positive should end; if it fails or gets deferred, the recurrence
counter will keep climbing and the next self-diagnose should
re-dispatch.)

2026-08-03 ~12:41Z (job `61e9de7d`, baseball-bingo — probed at 12:41:38Z.
`/healthz` 200 in 17ms and `/` 200 in 6ms on port 8790, uvicorn PID 71686
(parent 71682) up since 2026-07-30, `state = running`. DB `last_healthy_at`
was 20m38s stale at diagnosis fire (stamp 08:21:00 EDT / 12:21:00Z) —
refreshed to fresh by the natural 12:41:41Z healthcheck-all tick that
landed 3s after this diagnose picked up, no inline kickstart needed.
`healthcheck.out.log` gap 12:21:07Z → 12:41:41Z (20m34s slip / four
missed 5-min ticks). Concurrent atlas twin `7a19aaf7` running in same
dispatch window (both enqueued at 12:41:04Z, same event tick — the
queued-but-unresolved dedup race still holds since the prevention patch
never landed). **Critical finding**: prior server-patch `5dfebb42` from
`~11:54Z` completed but the fix was **never committed or pushed**. The
session made the edits to `src/runner/events.py` (`_check_project_health`
+ `_resolve_probe_decision` helper) AND added 6 passing tests to
`tests/test_pure_functions.py`, but the workspace `workspace_synced` event
records only `canonical fast-forwarded from origin` (i.e. no local commits
to push). The session ended after the test run without a git commit,
git push, TASK_COMPLETE marker, or code_review invocation. `git log
origin/main -- src/runner/events.py` still shows `197f239` (pre-patch) as
the latest touch — the changes were thrown away when the workspace was
GC'd. Also noted: guard hook mis-fired on a benign `find` command
containing the protected-path substring — separate secondary bug worth
tightening. Fiftieth recurrence — same false-positive signature; live-probe
gate STILL un-landed. Re-dispatching a fresh server-patch with explicit
COMMIT-AND-PUSH-BEFORE-EXIT instructions.)

**Fifty occurrences** across atlas and baseball-bingo. Server-patch
`5dfebb42` dispatched 2026-08-03 11:54Z made the edits + tests but
**never committed** (see 50th entry above); re-dispatched fresh
`server-patch` at 2026-08-03 12:44Z with explicit commit/push
requirements + INV-13 code-review gate reminder.

2026-08-03 ~14:29Z (job `b3b68a9e`, atlas — probed at 14:29:39Z.
`/` 200 in 63ms on port 8791, all three atlas launchd processes healthy
(PIDs 24233 / 81428 / 81432, `state = running`; the `-15` LastExitStatus
on the two sub-services is STALE from a prior restart cycle, not a
live crash). `last_healthy_at` at diagnosis fire was 21m11s stale
(stamp 14:08:27Z vs current 14:29:39Z); refreshed to 39s old by the
14:29:52Z healthcheck-all tick that fired 13s AFTER this diagnose
picked up, no inline kickstart needed. Preceding `healthcheck.out.log`
gap 13:47:17Z → 14:08:28Z (21m11s slip / four missed 5-min ticks)
followed by 14:08:28Z → 14:29:52Z (21m24s slip / four missed 5-min
ticks) — two back-to-back slips, the second of which fired this
trigger. Same macOS-sleep-cadence-slip signature as recurrences 43–50.
Concurrent baseball-bingo twin `9e0b1a78` running in same dispatch
window (both enqueued at 14:29:11Z, same event tick — the
queued-but-unresolved dedup race still holds).

**Fifty-first recurrence. CRITICAL META-FINDING**: the second
server-patch `2bfb6d20` dispatched 2026-08-03 12:44Z (08:44 EDT) DID
commit locally as `4330b2f` (+415/-5, 13 new tests, all 61 event
tests green, code-review agent invoked) — but the workspace was
never pushed to origin before job completion. Same PATTERN as prior
patch `5dfebb42` (which never committed at all), same OUTCOME
(fix not on origin/main). `workspace_synced` event on this job reads
`"canonical fast-forwarded from origin"` — the runtime canonical
pulled what origin already had, but the workspace's local `4330b2f`
was garbage-collected with the workspace directory. Verified: `git
cat-file -e 4330b2f` in the runtime clone reports "malformed object
name"; commit is gone. Two consecutive server-patch attempts have
failed to actually land the same fix.

**Root cause of the meta-bug is NOT in this skill's lane** — it's in
`src/runner/workspaces.py` (or the session-finalization hook that's
supposed to `git push` workspace commits before ff-syncing the
canonical). This is a **medium-risk server-code bug** that requires a
`server-patch` to `src/runner/workspaces.py` and the session teardown
path. Diagnose-only from this session — NOT re-dispatching a third
server-patch for the events.py fix until the workspace-push bug is
addressed, since it would land in the same trap.

No inline action taken on atlas — it's healthy, the false-positive
class continues to fire, and dispatching more one-off server-patches
just burns cycles without landing the fix. Owner action needed:
investigate why `src/runner/workspaces.py` isn't pushing workspace
commits back to origin after session completion, then re-dispatch
the events.py live-probe gate (spec still valid, unchanged).)

2026-08-03 ~16:09Z (job `5e0d207e`, atlas — probed at 16:09:37Z.
`/` returned HTTP 200 in 58ms on port 8791. All three atlas launchd
processes healthy: `com.assistant.project.atlas` PID 24233 (uptime
2d 21h), `atlas-dash-scheduler` PID 81428 (uptime 3d 11h),
`atlas-pm-edge` PID 81432 (uptime 3d 11h); the `-15` LastExitStatus on
each launchctl row is stale from a prior restart cycle, not a live
crash. `last_healthy_at` at diagnosis fire was 34m26s stale (stamp
15:35:32Z vs current 16:09:37Z); refreshed to 19s old by the natural
16:09:58Z healthcheck-all tick that fired ~20s AFTER this diagnose
picked up, so no inline kickstart needed. `healthcheck.out.log` gap
15:35:32Z → 16:09:58Z (34m26s slip / **six** missed 5-min ticks — the
longest slip in the current recurrence run). Concurrent baseball-bingo
row also fresh (staleness 19.7s), so twin was NOT dispatched this tick
(single-fire this time — the queued-but-unresolved dedup race just
happened not to race). Same macOS-sleep-cadence-slip signature as
recurrences 43–51.

**Fifty-second recurrence.** Per the 51st entry above, NOT
re-dispatching a third server-patch for the `events.py` live-probe gate:
two prior server-patches (`5dfebb42` never committed, `2bfb6d20`
committed as `4330b2f` but the workspace commit was garbage-collected
before push) have proven that the workspace-push meta-bug in
`src/runner/workspaces.py` traps any fix landed via the normal
`server-patch` lane. Verified this session: `git log origin/main --
src/runner/events.py` still shows `197f239` as the latest touch (fix
never landed on origin/main). Until the workspace-push bug is fixed,
re-dispatching this patch just repeats the same trap. No inline action
taken on atlas — it's healthy; healthcheck-all self-resumed 21s after
the diagnose fired, and the false-positive class continues to fire on
its own cadence-slip signature.)

2026-08-03 ~17:02Z (job `01a572fd`, atlas — probed at 17:02:02Z.
`/` returned HTTP 200 on port 8791. All three atlas launchd processes
healthy: `com.assistant.project.atlas` PID 24233 (uptime 2d 21h 54m),
`atlas-dash-scheduler` PID 81428 (uptime 3d 12h 32m), `atlas-pm-edge`
PID 81432 (uptime 3d 12h 32m); the `-15` LastExitStatus on each
launchctl row is stale from a prior restart cycle, not a live crash.
`last_healthy_at` at diagnosis fire was 27m15s stale (stamp 16:35:14Z
vs current 17:02:02Z); refreshed to 11s old by the natural 17:02:29Z
healthcheck-all tick that fired ~27s AFTER this diagnose picked up,
so no inline kickstart needed. `healthcheck.out.log` gap 16:35:14Z →
17:02:29Z (27m15s slip / **five** missed 5-min ticks), preceded by a
normal-cadence run 16:09:58Z → 16:15:00 → 16:20:01 → 16:25:02 →
16:30:11 → 16:35:14, then the slip. Concurrent baseball-bingo row also
fresh (staleness ~11s), so twin was NOT dispatched (single-fire this
tick). Same macOS-sleep-cadence-slip signature as recurrences 43–52.

**Fifty-third recurrence.** Per the 51st entry above, still NOT
re-dispatching a third `server-patch` for the `events.py` live-probe
gate: the workspace-push meta-bug in `src/runner/workspaces.py` /
session-finalization continues to trap the fix in the runtime clone
before it reaches origin. Verified this session: last commit touching
`src/runner/events.py` on origin/main is still `197f239` (pre-patch).
Owner action still needed on the workspace-push meta-bug before the
events.py fix can land through the normal patch lane. No inline action
taken on atlas — it's healthy; healthcheck-all self-resumed 27s after
this diagnose picked up. Cadence has since returned to normal 5-min
ticks (confirmed by post-fire tick at 17:02:29Z).)

2026-08-03 ~17:01Z (job `ba818f6f`, baseball-bingo — the concurrent
twin of atlas job `01a572fd` immediately above. Both were enqueued at
13:01:33.22–13:01:33.24 EDT (17:01:33Z), before the natural 17:02:29Z
healthcheck-all tick refreshed either project's `last_healthy_at`.
The atlas session (which ran first) mis-reported this fire as a
"single-fire this tick" — it wasn't; the baseball-bingo twin was
already enqueued, just picked up ~26 min later on the runner queue.
baseball-bingo verified healthy at 17:02+: `/healthz` returned
`{"status":"ok"}` (HTTP 200) on port 8790; PID 71682 uvicorn process
uptime 3d 13h 23m, out.log shows continuous 200s throughout the
"stale" window (many `GET /healthz HTTP/1.1 200 OK` entries).
`last_healthy_at` refreshed by the 17:02:29Z natural tick to ~38s
old by the time this session probed, so no inline kickstart needed.
Same macOS-sleep-cadence-slip signature (16:35:14Z → 17:02:29Z, five
missed 5-min ticks). No inline action taken — project is healthy,
events.py live-probe gate remains un-landed pending the workspace-push
meta-bug fix. Fifty-fourth recurrence; twin-fires-per-slip pattern
still holds (the atlas entry's "single-fire" note above is corrected
by this entry).

2026-08-03 ~17:53Z (job `9ae1fd83`, baseball-bingo answered `/healthz`
200 in 1.5ms and `/` 200 in 7.1ms on port 8790, `last_healthy_at` age
20m38s at trigger fire — refreshed to 13s old by the time the direct
probe ran; `healthcheck.out.log` gap 17:32:48Z → 17:53:23Z (20-min
slip past the 5-min cadence, i.e. four missed 5-min ticks in a row),
project PID 71682 up 3d14h stable; healthcheck-all had already
self-resumed at 17:53:23Z before diagnosis ran — no inline kickstart
needed. Historical anyio `TaskHandle` ImportError bursts in
`project.baseball-bingo.err.log` are still from the July 30 23:40
initial startup (err.log unchanged since; process uptime 3d14h and
stable); anyio exports `TaskHandle` correctly at the current
interpreter state. Fifty-fifth recurrence — baseball-bingo-only fire
in the dispatch window at diagnosis time; no concurrent atlas twin
observed for this slip. `events.py` live-probe gate STILL un-landed.

2026-08-03 ~17:54Z (job `83096a78`, atlas twin of baseball-bingo
`9ae1fd83` immediately above — same 17:32:48Z → 17:53:23Z 20-min slip
/ four missed 5-min ticks signature. Atlas answered `/` 200 in 34ms
on port 8791, `last_healthy_at` age 10s at diagnosis — already
refreshed to fresh by the 17:53:23Z self-resumed tick before this
diagnose loaded. All three atlas launchd processes healthy with PIDs
24233/81428/81432, state `running` (the `-15` LastExitStatus entries
are stale from prior restart cycles, not live crashes).
healthcheck-all self-resumed at 17:53:23Z before diagnosis ran — no
inline kickstart needed. Fifty-sixth recurrence — corrects the
baseball-bingo 55th entry's "no concurrent atlas twin observed" note;
twin-fires-per-slip pattern still holds. Same false-positive signature;
per recurrences 51–54, still NOT re-dispatching a third server-patch for
the `events.py` live-probe gate — the workspace-push meta-bug in
`src/runner/workspaces.py` continues to trap the fix in the runtime
clone before it reaches origin (last touch of `src/runner/events.py`
on origin/main is still `197f239`, pre-patch). Owner action still
needed on the workspace-push meta-bug before the events.py fix can
land through the normal patch lane.)

2026-08-03 ~18:24Z (job `fa287ee8`, atlas — probed at 18:24:16Z.
`/` returned HTTP 200 in 30ms on port 8791. All three atlas launchd
processes healthy with PIDs 24233 / 81428 / 81432, state `running`
(the `-15` LastExitStatus entries are stale from prior restart cycles,
not live crashes). `last_healthy_at` at diagnosis fire was ~20m49s
stale (stamp 18:03:27Z vs probe 18:24:16Z); refreshed to fresh by the
18:24:06Z natural healthcheck-all tick that fired ~10s BEFORE the
direct probe ran — no inline kickstart needed. `healthcheck.out.log`
gap 18:03:27Z → 18:24:06Z (20m39s slip / four missed 5-min ticks),
preceded by 17:53:23Z → 17:58:26Z → 18:03:27Z on normal cadence and
followed immediately by the recovery tick. Same macOS-sleep-cadence-slip
signature as recurrences 43–56. Fifty-seventh recurrence. Per the
51st entry, still NOT re-dispatching a third `server-patch` for the
`events.py` live-probe gate — the workspace-push meta-bug in
`src/runner/workspaces.py` / session-finalization continues to trap
the fix in the runtime clone before it reaches origin (verified: last
touch of `src/runner/events.py` on origin/main is still `197f239`,
pre-patch). Owner action still needed on the workspace-push meta-bug
before the events.py fix can land through the normal patch lane. No
inline action taken on atlas — it's healthy; the pre-existing
`invalid input syntax for type uuid: "AAPL"` bug in
`.next/server/app/api/atlas/{assets,candles}/route.js` is still
present in stderr but unrelated to healthcheck and root `/` still
serves 200.)

2026-08-03 ~19:41Z (job `c057fea4`, baseball-bingo twin of atlas job
`2c663dd3` — both enqueued at 19:40:37Z, 13ms apart, but this
baseball-bingo diagnose reported in AFTER the atlas twin had already
kickstarted `healthcheck-all` at 19:41:16Z. At probe time
(19:41:09Z curl), baseball-bingo answered `/healthz` 200 and root `/` 200
on port 8790, PID 71682 (uvicorn started 3d16h ago, stable). Manual
`healthcheck-all` invocation refreshed `last_healthy_at` to
2026-08-03 19:42:00Z (~14s stale at check), then the natural 19:41:16Z
tick — from the atlas twin's kickstart — was already recorded in
`healthcheck.out.log`. Six historical anyio `TaskHandle` ImportError
bursts in `project.baseball-bingo.err.log` are still all from the July
30 23:40 initial partial pip-install (pre-restart PID 3619) and no
longer relevant (verified: `from anyio._core._tasks import TaskHandle`
succeeds cleanly at anyio 4.14.2 in shared venv). Fifty-ninth
recurrence — dispatch-window twin of the atlas 58th entry immediately
above; no additional kickstart needed since the atlas twin had already
resumed cadence 7s before this job's probe. Same
macOS-sleep-cadence-slip signature as recurrences 43–58. Per the 51st
entry, still NOT re-dispatching a third `server-patch` for the
`events.py` live-probe gate — the workspace-push meta-bug in
`src/runner/workspaces.py` / session-finalization continues to trap the
fix in the runtime clone before it reaches origin. Owner action on
the workspace-push meta-bug remains the true unblock for the events.py
live-probe fix that would zero these false positives.)

2026-08-03 ~19:40Z (job `2c663dd3`, atlas twin of baseball-bingo job
`c057fea4` — both enqueued at 19:40:37Z, 13ms apart. Atlas answered `/`
200 in 60ms on port 8791 at diagnosis. All three atlas launchd
processes healthy with PIDs 24233 / 81428 / 81432, state `running` (the
`-15` LastExitStatus entries are stale). `last_healthy_at` at diagnosis
was 21m19s stale (stamp 19:19:46Z vs probe 19:40:56Z). `healthcheck-all`
had no PID — cadence had stopped. `healthcheck.out.log` gap
19:19:46Z → 19:41:16Z (21m30s / four missed 5-min ticks); inline
`launchctl kickstart -k gui/$UID/com.assistant.healthcheck-all`
resumed cadence at 19:41:16Z, both atlas and baseball-bingo
`last_healthy_at` refreshed to ~7s old. Fifty-eighth recurrence — same
macOS-sleep-cadence-slip signature as recurrences 43–57. Per the 51st
entry, still NOT re-dispatching a third `server-patch` for the
`events.py` live-probe gate — the workspace-push meta-bug in
`src/runner/workspaces.py` / session-finalization continues to trap the
fix in the runtime clone before it reaches origin (last touch of
`src/runner/events.py` on origin/main is still `197f239`, pre-patch).
Owner action still needed on the workspace-push meta-bug before the
events.py fix can land through the normal patch lane. No inline action
taken on atlas — it's healthy; the pre-existing
`invalid input syntax for type uuid: "AAPL"` bug in
`.next/server/app/api/atlas/{assets,candles}/route.js` is unrelated
to healthcheck and root `/` still serves 200.)

**Concrete server-patch spec** (`src/runner/events.py:300` `_check_project_health`):
insert a live-probe gate before `enqueue_job`. Between lines 323-330,
for each `slug` returned by `_should_trigger_project_diagnose`, fetch
the project's `port` and issue `curl -sf -m 3 http://localhost:<port><healthcheck_path>`
(or an async httpx GET). If it returns 200, skip the enqueue and just
refresh `last_healthy_at` inline (or leave for the next healthcheck-all
tick). Only enqueue diagnose when the live probe also fails. This
converts the 28+ false positives to zero without changing the trigger
semantics for genuine outages. Cost: one HTTP call per slug per tick
(negligible; already happens in healthcheck-all)._

2026-08-03 ~21:48Z (job `aaa710c0`, atlas-only fire — no concurrent
baseball-bingo twin observed this slip despite both sharing the same
cadence, and no baseball-bingo self-diagnose in the last 2h in the DB;
possible race in the events loop tick, unimportant since both projects
were healthy). Atlas answered `/` HTTP 200 on port 8791; all three
launchd processes healthy with PIDs 24233 / 81428 / 81432 (main web
uptime 3d02h, sub-services 3d17h — stable). `last_healthy_at` at
diagnosis was 20m20s stale (stamp 21:27:54Z vs trigger evaluation
21:48:14Z — dead-on the 20-min threshold). `healthcheck.out.log` gap
21:27:54Z → 21:48:15Z (20m21s / four missed 5-min ticks). By the time
the diagnose skill loaded and probed (~21:53Z), `healthcheck-all` had
already self-resumed at 21:48:15Z and again at 21:53:16Z — no inline
kickstart needed. Sixtieth recurrence — same macOS-sleep-cadence-slip
signature as recurrences 43–59. Per the 51st entry, still NOT
re-dispatching a `server-patch` for the `events.py` live-probe gate —
the workspace-push meta-bug documented above continues to trap the
fix in the runtime clone before it reaches origin. Owner action on
the workspace-push meta-bug remains the true unblock for the
events.py live-probe fix that would zero these false positives.
Prior healthcheck.out.log gaps in the same session (20:26:29Z →
21:02:47Z = 36m, and 21:27:54Z → 21:48:15Z = 20m) confirm the
cadence-slip pattern is still active on this Mini.)

2026-08-03 ~22:23Z (job `348ec5db`, atlas-only fire — no concurrent
baseball-bingo twin observed this slip). Atlas answered `/` HTTP 200
in 64ms on port 8791; all three launchd processes healthy with PIDs
24233 / 81428 / 81432. `last_healthy_at` stamp 22:03:19Z vs diagnosis
probe 22:23:50Z (20m31s stale — dead-on the 20-min threshold).
`healthcheck.out.log` gap 22:03:19Z → 22:24:01Z (20m42s / four
missed 5-min ticks) — cadence had paused. Ticked inline via
`launchctl kickstart -k gui/$(id -u)/com.assistant.healthcheck-all`;
`last_healthy_at` refreshed to <1s at 22:24:00Z. Sixty-first
recurrence — same macOS-sleep-cadence-slip signature as 43–60. Per
the 51st entry, still NOT re-dispatching a third `server-patch` for
the `events.py` live-probe gate; the workspace-push meta-bug in
`src/runner/workspaces.py` / session-finalization continues to trap
the fix in the runtime clone before it reaches origin (last touch of
`src/runner/events.py` on origin/main is still `197f239`, pre-patch).
Owner action still needed on the workspace-push meta-bug before the
events.py fix can land through the normal patch lane.)

2026-08-03 ~23:49Z (job `24bb4633`, baseball-bingo-only fire — no
concurrent atlas twin observed at diagnosis time). Baseball-bingo
answered `/healthz` HTTP 200 in 11ms and `/` HTTP 200 in 5.5ms on port
8790; project PID 71682 up 3d20h without restart. `last_healthy_at`
stamp 23:14:18Z vs diagnosis probe ~23:49:35Z (35m17s stale — seven
missed 5-min ticks past the 20-min threshold). `healthcheck.out.log`
gap 23:14:18Z → 23:49:46Z (35m28s). Kickstarted inline via
`launchctl kickstart -k gui/$(id -u)/com.assistant.healthcheck-all`;
next tick landed at 23:49:46Z, `last_healthy_at` refreshed.
Sixty-second recurrence — same macOS-sleep-cadence-slip signature as
43–61. Per the 51st entry, still NOT re-dispatching a third
`server-patch` for the `events.py` live-probe gate; workspace-push
meta-bug continues to trap that fix in the runtime clone. Owner
action on the workspace-push meta-bug remains the true unblock.)

2026-08-03 ~23:49Z (job `d8cbf7aa`, atlas twin of the baseball-bingo
diagnose immediately above — both fired for the same 35m28s cadence
slip). Atlas answered `/` HTTP 200 in 110ms on port 8791; all three
launchd processes healthy (main PID 64303, dash-scheduler 62602,
pm-edge 62600). `last_healthy_at` stamp 23:14:18Z vs diagnosis probe
23:49:33Z (35m15s stale, seven missed 5-min ticks past the 20-min
threshold). `healthcheck.out.log` gap 23:14:18Z → 23:49:46Z
(35m28s). pmset log confirms Mini entered Maintenance Sleep at
2026-08-03 19:33:05 -0400 (23:33:05Z) and DarkWoke at 19:48:39 -0400
(23:48:39Z) — the sleep window overlaps the missed ticks. No inline
kickstart needed: the concurrent baseball-bingo twin (`24bb4633`)
had already kickstarted healthcheck-all, and this diagnose's own
manual `bash scripts/healthcheck-all.sh` invocation ticked in the
same 23:49:44-46Z window (atlas last_healthy_at refreshed to <5s).
Sixty-third recurrence — twin-fires-per-slip pattern continues; per
the 51st entry, still NOT re-dispatching a third `server-patch` for
the `events.py` live-probe gate; workspace-push meta-bug continues
to trap that fix in the runtime clone. Owner action on the
workspace-push meta-bug remains the true unblock.)

2026-08-13 ~21:10Z (job `05fcf87c`, atlas answered `/` 200 in 58ms on
port 8791, `last_healthy_at` age at diagnosis was ~33m but the DB row
had already self-refreshed to 17:10:32-04 (~3m old) by the time the
diagnose loaded — `healthcheck.out.log` shows a clean 54-min gap
20:16:59Z → 21:10:32Z (ten missed 5-min ticks in a row, all prior runs
reported `checked=2 healthy=2 failed=0`), all three atlas launchd
processes healthy (PIDs 76959/5537/76965), `project.atlas.out.log`
untouched since Aug 11 confirming the Next.js process hasn't restarted.
Sixty-fourth recurrence — same sleep-throttled cadence-slip signature
as the 62nd/63rd; still no live-probe gate in `events.py` (workspace-push
meta-bug remains the true blocker per the 51st entry). No inline
kickstart needed this time — natural 21:10:32Z tick resumed cadence
before the diagnose loaded. Twin baseball-bingo diagnose was NOT
dispatched this window despite the same DB staleness, per the 39th
entry's asymmetric-fire observation.)

2026-08-13 ~21:15Z (job `b4f341f0`, baseball-bingo answered `/healthz` 200
in 2.4ms and `/` 200 in 5.8ms on port 8790; `last_healthy_at` stamp
21:10:32Z, ~4m40s old at diagnosis and refreshing normally. Same
54-min slip 20:16:59Z → 21:10:32Z as the atlas 64th entry above — this
IS the delayed baseball-bingo twin the atlas entry noted as "NOT
dispatched"; the trigger fired ~5 min after the natural resume, so
diagnosis loaded into an already-recovered window. Project PID 73316
healthy, launchd `state = running`, uvicorn log shows a recent clean
restart to PID 73320. No inline kickstart needed. Sixty-fifth
recurrence — same sleep-throttled cadence-slip signature; live-probe
gate still un-landed. Correction to the 64th entry: the twin DID fire,
just outside its dispatch window.)

2026-08-13 ~21:10:28Z (job `73d48aac`, atlas answered `/` 200 in 37ms on
port 8791; `last_healthy_at` was 0.99m old at diagnosis. Back-to-back
duplicate atlas fire from the same 54-min slip that produced the 64th
recurrence: event trigger loop re-evaluated `last_healthy_at` and
dispatched a second atlas diagnose 4s BEFORE the natural 21:10:32Z
healthcheck tick refreshed the DB row (my job queued 21:10:28Z, tick
fired 21:10:32Z), so this session loaded into an already-recovered
window while the prior diagnose `05fcf87c` was still running its own
verification. All three atlas launchd processes healthy — main web PID
76959 (2d+ uptime, `project.atlas.out.log` untouched since Aug 11),
pm-edge 76965 (2d+), dash-scheduler 5537 (7h+). No inline kickstart
needed. Sixty-sixth recurrence — same sleep-throttled cadence-slip
signature; live-probe gate still un-landed. New wrinkle: the event
trigger's own re-evaluation cadence can re-fire the SAME project
before either the natural healthcheck tick or the in-flight diagnose
job closes the loop, so a single slip can produce N atlas diagnoses,
not just the twin-fires-per-slip pattern documented from the 43rd
onward. Not re-dispatching a server-patch — workspace-push meta-bug
blocker per the 51st entry still stands.)

2026-08-13 ~21:46Z (job `8fd47fb6`, baseball-bingo diagnose). At probe
(21:46:24Z) baseball-bingo answered `/healthz` 200 locally AND publicly
via Cloudflare tunnel (`https://bingo.chrispiserchia.com/healthz` 200),
and root `/` 200 on port 8790, PID 73316 (uvicorn 18h52m uptime,
stable). `last_healthy_at` at diagnosis was 37s old
(21:45:47Z vs probe 21:46:24Z) — trigger fired based on the pre-recovery
DB row. `healthcheck.out.log` gap 21:25:37Z → 21:45:48Z (20m11s, three
missed 5-min ticks) — canonical macOS-sleep-cadence-slip; the 21:45:48Z
tick reported `checked=2 healthy=2 failed=0` and refreshed
`last_healthy_at` before this job hit its probes. No inline kickstart
needed (natural tick already recovered). Sixty-seventh recurrence.
Historical anyio `TaskHandle` ImportError bursts in
`project.baseball-bingo.err.log` still present from the July 30
partial pip-install (pre-restart PID 3619) and still not relevant —
verified `from anyio._core._tasks import TaskHandle` succeeds cleanly
at anyio 4.14.2 in the shared venv, and the FileResponse code path
(which was the failure signature) returned 200 on root `/`. Per the
51st entry, still NOT re-dispatching `server-patch` for the events.py
live-probe gate — workspace-push meta-bug blocker per the 51st entry
still stands.)

2026-08-13 ~21:45:38Z (job `5338ceff`, atlas diagnose — twin of the
baseball-bingo `8fd47fb6` entry immediately above from the SAME
21:25:37Z → 21:45:48Z slip). Atlas answered `/` 200 in 22.9ms on
port 8791; `last_healthy_at` refreshed to 21:45:47Z by the natural
21:45:48Z tick just 10s AFTER my job was queued and 9s BEFORE this
session loaded, so diagnosis dropped into an already-recovered
window. All three atlas launchd processes healthy — main web PID
76959, pm-edge 76965, dash-scheduler 5537, launchd `state =
running` for each. This is the SECOND slip in ~90 min (the first,
20:16:59Z → 21:10:32Z, produced recurrences 64/65/66); today
demonstrates that N-diagnoses-per-slip (66th wrinkle) and
multiple-slips-per-day now compound. Noted but out of scope for
self-diagnose (both are pre-existing app-level issues, NOT the
trigger cause): (a) `project.atlas.err.log` shows recurring
`invalid input syntax for type uuid: "AAPL"` from
`/api/atlas/assets` and `/api/atlas/candles` — the route handlers
are treating a ticker symbol as a UUID column ($1); (b)
dash-scheduler APScheduler is missing 15-min interval jobs by
3–12 minutes with "maximum number of running instances reached (1)"
during the sleep windows. Filed for a future atlas-patch cycle to
pick up. Sixty-eighth recurrence — same sleep-throttled
cadence-slip signature; live-probe gate still un-landed. Not
re-dispatching a server-patch — workspace-push meta-bug blocker
per the 51st entry still stands.); 2026-08-13 ~22:31Z (job
`34ada940`, baseball-bingo answered `/healthz` 200,
`last_healthy_at` age ~30m at diagnosis — `healthcheck.out.log`
last tick 22:00:52Z with prior gap 20:16→21:10 (54 min) and
21:25→21:45 (20 min) both matching macOS sleep windows; project
PID 73320 healthy with 19h37m uptime; healthcheck-all invoked
inline and resumed at 22:31:44Z. Sixty-ninth recurrence, same
signature.); 2026-08-13 ~22:32Z (job `ab5c009a`, atlas diagnose —
twin of `34ada940` from the SAME 22:00:52Z → 22:32:49Z (~32m)
slip). Atlas answered `/` 200 in 51.7ms on port 8791;
`last_healthy_at` age ~31m at diagnosis (22:00:52Z DB row vs
probe 22:32:03Z). All three atlas launchd services healthy —
main web PID 76959, pm-edge 76965, dash-scheduler 5537, all with
2d+ uptime and launchd `state = running`. Inline
`launchctl kickstart -k gui/<uid>/com.assistant.healthcheck-all`
resumed the timer at 22:32:49Z and `last_healthy_at` refreshed
to 7.75s. Seventieth recurrence — canonical
sleep-throttled-cadence-slip; live-probe gate still un-landed.
Two-diagnoses-per-slip (baseball-bingo 69th + atlas 70th from
the shared 22:00→22:32 slip) — matches the twin-fires-per-slip
pattern from the 43rd onward. Not re-dispatching a server-patch
— workspace-push meta-bug blocker per the 51st entry still
stands.); 2026-08-14 ~00:29Z (job `b8bf801f`, baseball-bingo
answered `/healthz` 200 in 8.8ms and `/` 200 in 3.5ms on port
8790; `last_healthy_at` age 36m30s at diagnosis
(2026-08-13T23:53:03Z DB stamp vs probe 00:29:33Z);
`healthcheck.out.log` last write matched exactly at 19:53 local
(7 missed 5-min ticks). `com.assistant.healthcheck-all` PID `-`,
kickstarted inline via `gui/$(id -u)/com.assistant.healthcheck-all`;
cadence resumed at 00:29:45Z and `last_healthy_at` refreshed to
7.2s. Seventy-first recurrence — same
sleep-throttled-cadence-slip signature; live-probe gate still
un-landed. Baseball-bingo-only fire in the dispatch window at
diagnosis time; no concurrent atlas twin observed. Not
re-dispatching a server-patch — workspace-push meta-bug blocker
per the 51st entry still stands.); 2026-08-14 ~00:34Z (job
`e597c566`, atlas twin arriving late for the same 23:53Z → 00:29Z
sleep-slip gap that produced recurrence #71 — atlas answered `/`
200 in 34ms on port 8791, all three atlas launchd services healthy
with PIDs 76959 (web) / 5537 (dash-scheduler) / 76965 (pm-edge).
`pmset -g log` confirmed DarkWake at 20:28:54 local — Mac was
asleep from ~19:53 to 20:28. `last_healthy_at` had already
refreshed to 4m17s at diagnosis time (healthcheck-all self-recovered
at 00:29:45Z), then kickstarted inline anyway and re-refreshed to
3s. Seventy-second recurrence — canonical
sleep-throttled-cadence-slip; concurrent baseball-bingo twin was
recurrence #71 from the SAME slip window, confirming
twin-fires-per-slip pattern remains active even when the twins
land in different diagnose jobs 5+ minutes apart. Live-probe gate
still un-landed; not re-dispatching a server-patch — workspace-push
meta-bug blocker per the 51st entry still stands.); 2026-08-15 ~04:56Z
(job `3e5c85b1`, baseball-bingo answered `/healthz` 200 on port 8790,
uvicorn PID 73320 (parent 73316) up since 2026-08-13. DB `last_healthy_at`
was 04:22:37Z, i.e. 34m stale at diagnosis fire; `healthcheck.out.log`
last tick 04:22:38Z (six missed 5-min ticks in a row: 04:27/32/37/42/47/52).
Concurrent `list_projects` showed atlas frozen at the SAME 04:22:37Z
stamp — canonical shared-cadence fingerprint. `com.assistant.healthcheck-all`
`state = not running` (idle between ticks, `last exit code = 0`, `runs = 8277`)
so kickstarted inline via `gui/$(id -u)/com.assistant.healthcheck-all`;
cadence resumed at 04:58:11Z and BOTH baseball-bingo and atlas
`last_healthy_at` refreshed to <1s. Also re-verified the historical anyio
`TaskHandle` ImportError traces surfaced by `read_project_logs` — anyio
4.14.2 in the shared venv exports `TaskHandle` cleanly; these traces are
stale from a pre-restart PID and NOT the source of this fire. Seventy-third
recurrence — canonical sleep-throttled-cadence-slip; twin-fires-per-slip
pattern held (atlas was silent this event tick but showed the same
04:22:37Z fingerprint in `list_projects`). Live-probe gate STILL un-landed
after 73 recurrences; not re-dispatching a server-patch — workspace-push
meta-bug blocker per the 51st entry still stands.); 2026-08-15 ~05:39Z
(job `065de0d5`, baseball-bingo answered `/healthz` HTTP 200 on port 8790,
uvicorn PID 73316 up since 2026-08-13. DB `last_healthy_at` was 05:18:47Z
at trigger fire, i.e. ~20m stale; `healthcheck.out.log` had TWO adjacent
sleep-slip gaps: 04:22:38Z → 04:58:11Z (35 min, six missed 5-min ticks)
AND 05:18:47Z → 05:39:05Z (20 min, three missed ticks — the one that
crossed the 20-min threshold and fired this trigger). `pmset -g log`
showed sleep/wake assertion churn at 01:35 local + subsequent
MaintenanceWake / DarkWake events consistent with overnight sleep windows.
By the time this diagnose job's probes ran, the natural 05:39:05Z tick
had already refreshed `last_healthy_at` to <30s old (verified via a
second `mcp__projects__get_project` call — no kickstart needed). The
stale ImportError tracebacks for `anyio._core._tasks.TaskHandle` in the
tail of `read_project_logs` are again NOT the source: anyio 4.14.2 in
the shared venv exports `TaskHandle` cleanly, and the tail's LAST lines
are `Uvicorn running on http://127.0.0.1:8790` on PID 73320 (child of
73316) — the traces are historical from a pre-restart PID. Seventy-fourth
recurrence — canonical sleep-throttled-cadence-slip; the twin-fires
pattern didn't fire (atlas was healthy at the same instant per
`healthcheck.out.log` `checked=2 healthy=2 failed=0`). Live-probe gate
STILL un-landed after 74 recurrences; not re-dispatching a server-patch —
workspace-push meta-bug blocker per the 51st entry still stands.);
2026-08-15 ~05:38Z (job `2c7f5606`, atlas answered `/` HTTP 200 in 38ms on
port 8791; all three atlas launchd services healthy — main web PID 76959
(uptime 3d 15h), pm-edge PID 76965 (uptime 3d 15h), dash-scheduler PID 46672
(uptime 19h). DB `last_healthy_at` at diagnosis fire matched the shared
frozen 01:39:05-04 (05:39:05Z) stamp across BOTH atlas and baseball-bingo —
canonical shared-cadence fingerprint. `pmset -g log` confirmed
`Entering Sleep state due to 'Dark Wake Thermal Emergency'` at
2026-08-15 01:19:59-04 (05:19:59Z) with Wake at 01:35:20-04 (05:35:20Z) —
Mac was asleep ~15m 21s bracketing the 20-min unhealthy threshold. By the
time this diagnose job's probes ran, the natural 01:39:05-04 healthcheck-all
tick had already refreshed `last_healthy_at` to <1s, so no kickstart was
needed (staleness ~1m 50s at report time, well within the 5-min cadence).
This is the SECOND self-diagnose fire in the same 2-hour window: prior
job `11028b1d` at 00:56Z resolved the earlier post-sleep gap, then a fresh
sleep at 01:20Z produced another 20-min stale window before the trigger's
20-min dedup expired. Seventy-fifth recurrence — canonical
sleep-throttled-cadence-slip; live-probe gate STILL un-landed; not
re-dispatching a server-patch — workspace-push meta-bug blocker per the
51st entry still stands.); 2026-08-15 ~06:10Z (job `410359b5`,
baseball-bingo answered `/healthz` HTTP 200 in 1.3ms on port 8790,
uvicorn PID 73320 up 2d 3h 38m since 2026-08-13. DB `last_healthy_at`
was 05:49:08Z at trigger fire, i.e. ~21m stale;
`healthcheck.out.log` shows THREE adjacent 20-min sleep-slip gaps:
04:22:38Z→04:58:11Z (35m, 6 missed ticks), 05:18:47Z→05:39:05Z (20m,
3 missed), and 05:49:09Z→06:09:58Z (20m, 3 missed — the one that
crossed the 20-min threshold and fired this trigger).
`com.assistant.healthcheck-all` `state = not running`, `last exit code
= 0`, `runs = 8288` (normal idle-between-ticks). By the time this
diagnose job probed, the natural 06:09:58Z tick had already refreshed
`last_healthy_at`; then I ran `bash scripts/healthcheck-all.sh` inline
to force `last_healthy_at → 06:31:21Z` (<1s) so the event trigger
wouldn't refire within its dedup window. Re-verified `TaskHandle`
imports cleanly at anyio 4.14.2 in the shared venv; the ImportError
tracebacks in the `read_project_logs` tail are stale from a
pre-restart PID (log ends with `Uvicorn running on
http://127.0.0.1:8790` on PID 73320), NOT the source of this fire.
Seventy-sixth recurrence — canonical sleep-throttled-cadence-slip;
twin-fires-per-slip didn't fire (atlas healthy at same
06:09:58Z tick, `checked=2 healthy=2 failed=0`). Live-probe gate
STILL un-landed after 76 recurrences; not re-dispatching a
server-patch — workspace-push meta-bug blocker per the 51st entry
still stands.); 2026-08-15 ~07:07Z (job `6f12c18f`, baseball-bingo
answered `/healthz` HTTP 200 with `{"status":"ok"}` on port 8790,
uvicorn PID 73320 up 2d 4h 27m since 2026-08-13, launchctl label
`com.assistant.project.baseball-bingo` PID 73316 stable. DB
`last_healthy_at` was 06:46:25Z at trigger fire, i.e. ~21m stale;
`healthcheck.out.log` shows a single 20m 44s sleep-slip gap
06:46:26Z → 07:07:10Z (3 missed 5-min ticks — the one that crossed
the 20-min threshold and fired this trigger). By the time this
diagnose probed, the natural 07:07:10Z tick had already refreshed
`last_healthy_at`; I then ran `bash scripts/healthcheck-all.sh`
inline once to force `last_healthy_at → 07:07:31Z` (<1s) so the
event trigger wouldn't refire within its dedup window. Re-verified
`from anyio._core._tasks import TaskHandle` succeeds cleanly at
anyio 4.14.2 in the shared venv; the ImportError tracebacks in the
`read_project_logs` tail are stale from a pre-restart PID (log
ends with `Uvicorn running on http://127.0.0.1:8790` on PID 73320),
NOT the source of this fire. Seventy-seventh recurrence — canonical
sleep-throttled-cadence-slip; twin-fires-per-slip didn't fire
(atlas healthy at same 07:07:10Z tick, `checked=2 healthy=2
failed=0`). Live-probe gate STILL un-landed after 77 recurrences;
not re-dispatching a server-patch — workspace-push meta-bug
blocker per the 51st entry still stands.); 2026-08-17 ~13:43Z
(job `675f7269`, atlas answered `/` HTTP 200 in 70ms on port
8791, all three launchd services healthy with PIDs
3251/3245/3252 (com.assistant.project.atlas / .atlas-dash-scheduler
/ .atlas-pm-edge). DB `last_healthy_at` was 2026-08-16T23:31:04Z
at trigger fire — a ~14 h 12 min stale window. `healthcheck.out.log`
shows a single massive gap 2026-08-16T23:31:04Z → 2026-08-17T13:48:18Z
(~170 missed 5-min ticks — by far the longest slip on record,
consistent with the Mini being asleep from ~23:31Z until the
user woke it around 13:48Z). Trigger enqueued at 13:43:36Z, 4m42s
BEFORE the first post-wake tick landed at 13:48:18Z, exact
signature of the "trigger fires on the first post-wake evaluation
before the resumed poller ticks" wrinkle documented at the top of
this section. By the time this diagnose ran, the 13:48:18Z natural
tick had already refreshed `last_healthy_at` to ~4m old; I then
ran `bash scripts/healthcheck-all.sh` inline once to force
`last_healthy_at → 13:53:42Z` (<1s) so the event trigger wouldn't
refire within its dedup window. App-level noise in
`project.atlas.err.log` — a UUID cast error from an `/api/atlas/candles`
call passing `"AAPL"` where the route expects a UUID — is unrelated
to the trigger (root `/` returns 200 and healthcheck is `/`);
tracked as a separate app-code issue, not dispatched from this
diagnose. Seventy-eighth recurrence — canonical sleep-throttled-
cadence-slip, first observation of a full overnight-sleep slip
(~14 h) rather than the early-morning power-throttle slips that
produced 43–77. Live-probe gate STILL un-landed after 78
recurrences; not re-dispatching a server-patch — workspace-push
meta-bug blocker per the 51st entry still stands.); 2026-08-17
~13:52Z (job `ca9acd12`, baseball-bingo answered `/healthz` HTTP
200 in 1.3ms on port 8790 AND `GET /` static-asset codepath 200
— the FileResponse → anyio.to_thread path that historically
threw `TaskHandle` ImportError works cleanly now. launchctl
label `com.assistant.project.baseball-bingo` PID 3253 stable.
DB `last_healthy_at` was 13:48:18Z at trigger fire — same
overnight sleep-slip gap as the 78th entry above (2026-08-16
T23:31:04Z → 2026-08-17T13:48:18Z, ~14h 17m, ≈171 missed 5-min
ticks). This is the twin-fire against baseball-bingo of the SAME
slip event that fired atlas as the 78th above — confirming the
"twin-fires-per-slip" wrinkle when both watched projects cross
the 20-min threshold together on wake. Natural 13:48:18Z +
13:53:19Z ticks already refreshed `last_healthy_at`; ran
`bash scripts/healthcheck-all.sh` inline once to force
`last_healthy_at → 13:53:47Z` (<1s) so the trigger wouldn't
refire within its dedup window. Re-verified `from
anyio._core._tasks import TaskHandle` succeeds cleanly at
anyio 4.14.2 in the shared venv AND `anyio.to_thread.run_sync`
completes cleanly in a fresh interpreter; the six `TaskHandle`
ImportError tracebacks in the `read_project_logs` tail are
stale from a pre-restart PID (log ends with `Uvicorn running on
http://127.0.0.1:8790` on PID 3289), NOT the source of this
fire. Seventy-ninth recurrence — canonical sleep-throttled-
cadence-slip, twin-fire pair with the 78th entry above (first
observed twin-fire on an overnight-sleep slip). Live-probe gate
STILL un-landed after 79 recurrences; not re-dispatching a
server-patch — workspace-push meta-bug blocker per the 51st
entry still stands.); 2026-08-17 ~13:44Z (job `a1ed0243`, atlas
answered `/` HTTP 200 in 27ms on port 8791, all three launchd
services healthy — same PIDs 3251/3245/3252 as the 78th above.
DB `last_healthy_at` was already refreshed to 13:53:47Z (~3.6m
old) by the prior 78th-entry job (`675f7269`) at the moment this
diagnose probed. **New wrinkle observed: intra-slip trigger
storm** — the same overnight sleep-slip that fired 78 and 79
above also enqueued the event trigger every minute at 13:43,
13:44, 13:45, 13:46, and 13:47Z (5 stacked atlas self-diagnose
jobs plus one manually-enqueued twin-diagnose `task`), because
each 60s trigger tick before the first post-wake healthcheck
poll landed at 13:48:18Z still saw `last_healthy_at` >20 min
stale. This confirms the "trigger fires on the first post-wake
evaluation before the resumed poller ticks" wrinkle from the
78th above extends to N-per-slip fires whenever the poller lag
exceeds the trigger's dedup window, not just twin fires across
projects. Cancelled the three duplicate downstream queued
self-diagnose siblings (`fb57a1b0`, `a3313fa0`, `3b4f54a3`) via
`UPDATE jobs SET status='cancelled'` with a note pointing at
this job — runner main.py:312 skips non-queued rows, so cancelled
siblings drop cleanly when their Redis pop lands. Left the
manually-enqueued sibling `488aa3f2` alone (it's a human-worded
twin-diagnose task, not an autonomous trigger duplicate).
Eightieth recurrence — canonical sleep-throttled-cadence-slip,
intra-slip trigger-storm sibling of the 78th above (5 stacked
atlas fires + 1 baseball-bingo twin from the same slip). Live-
probe gate STILL un-landed after 80 recurrences; not re-
dispatching a server-patch — workspace-push meta-bug blocker
per the 51st entry still stands. **Trigger cadence itself is
worth revisiting**: firing every 60s on the same stale
`last_healthy_at` produces N-per-slip queue amplification. A
1–2 min self-suppress after enqueue (or checking whether a
running/queued self-diagnose for the same slug already exists
before enqueuing another) would collapse this class to a
single fire per slip event.); 2026-08-17 ~13:57Z (job
`800e476c`, baseball-bingo probed via curl: `/healthz` 200,
`/` 200, `/static/app.js` 200, `/api/games` 200 — the
FileResponse → anyio.to_thread codepath that historically
threw `TaskHandle` ImportError works cleanly now. launchctl
label `com.assistant.project.baseball-bingo` PID 3253 stable,
python worker PID 3289, both ~14.5 min old — meaning the
process launched at ~13:43Z (during the same overnight
sleep-throttled slip that fired 78/79/80 above), and its
startup crash-loop caused the 20+ min unhealthy window that
triggered THIS diagnose. Once uvicorn stabilized on the
current PID, `last_healthy_at` refreshed to 13:53:47Z (~4m
old at probe time). Re-verified `from anyio._core._tasks
import TaskHandle` succeeds cleanly at anyio 4.14.2 in the
shared venv; the ImportError bursts in
`project.baseball-bingo.err.log` remain the July 30 stale
tracebacks documented since the 41st recurrence, not the
source of this trigger. DB queue shows the intra-slip
trigger-storm wrinkle noted in the 80th also fired here:
sibling self-diagnose jobs `43b047db` and `cbf1f87a` still
`queued` alongside my `running` `800e476c`, plus a
manually-enqueued `task` `488aa3f2` — three redundant
sibling diagnoses that will each rediscover a healthy
project. Eighty-first recurrence — canonical
sleep-throttled-cadence-slip against baseball-bingo,
intra-slip trigger-storm confirmed to affect
baseball-bingo just as it did atlas in the 80th. Not
cancelling the sibling diagnoses this time — they'll each
land the same "healthy, no action" finding and the audit
trail of intra-slip amplification is itself the point.
Live-probe gate still un-landed after 81 recurrences;
not re-dispatching a server-patch — workspace-push meta-bug
blocker per the 51st entry still stands. The self-suppress
suggestion from the 80th entry (skip enqueue if a
running/queued self-diagnose for the same slug exists) would
have collapsed this baseball-bingo storm to a single fire.);
2026-08-17 ~13:59Z (job `cbf1f87a`, baseball-bingo — the exact
sibling `cbf1f87a` that the 81st entry (job `800e476c`) named
as "still queued" when it filed. Confirming that sibling
prediction: probed baseball-bingo via curl at 13:59:39Z,
`/healthz` returned HTTP 200 with `{"status":"ok"}`, `/` HTTP
200, and `python -c "import anyio._backends._asyncio"` succeeds
cleanly in the shared venv (`TaskHandle` exports as expected
at line 204 of `anyio/_core/_tasks.py`, anyio 4.14.2). DB
`last_healthy_at` was 2026-08-17T13:58:19Z at diagnosis time
(~80s old — the natural healthcheck cadence resumed after
uvicorn stabilized on PID 3289 following the ~13:43Z startup
crash-loop noted in the 81st entry). No action needed —
project self-recovered before this sibling ran. Sibling
`43b047db` still queued behind this one at diagnosis time
will file the 83rd. Eighty-second recurrence — canonical
intra-slip trigger-storm follow-up, exactly as the 81st
predicted; the self-suppress guard (skip enqueue if a
running/queued self-diagnose for the same slug exists)
suggested in the 80th/81st would have collapsed
80/81/82 (and 83) to a single fire. Live-probe gate STILL
un-landed after 82 recurrences; still not re-dispatching
server-patch — workspace-push meta-bug blocker per the
51st entry still stands.); 2026-08-17 ~14:03Z (job
`43b047db`, baseball-bingo — the exact third sibling that
the 81st entry (job `800e476c`) named as "still queued"
alongside `cbf1f87a` when it filed, and that the 82nd
(job `cbf1f87a`) then named as "still queued behind this
one at diagnosis time will file the 83rd." Confirming both
sibling predictions in a single fire: probed baseball-bingo
via curl at 14:03:1Xz, 5/5 `/healthz` returned HTTP 200,
`/` HTTP 200, and the FileResponse-static-path probe
returned HTTP 200 — the anyio.to_thread codepath that
historically threw `TaskHandle` ImportError works cleanly.
DB `last_healthy_at` was 2026-08-17T14:03:20Z at diagnosis
time (~4s old — the natural healthcheck cadence has fully
resumed on the ~5m tick, no longer drifting from the
~13:43Z uvicorn crash-loop window). Shared-venv anyio
still 4.14.2 with `TaskHandle` exported cleanly; no
package churn between the 82nd and this fire. No action
needed — project self-recovered before this sibling ran,
as predicted. Sibling `488aa3f2` is a human-worded
twin-diagnose task still `running` (not an autonomous
trigger duplicate — kept alive per the 80th entry's
convention). Eighty-third recurrence — canonical
intra-slip trigger-storm terminal sibling, exactly as
the 81st AND 82nd predicted; the self-suppress guard
(skip enqueue if a running/queued self-diagnose for the
same slug exists) suggested in the 80th/81st/82nd would
have collapsed 80/81/82/83 to a single fire. Live-probe
gate STILL un-landed after 83 recurrences; still not
re-dispatching server-patch — workspace-push meta-bug
blocker per the 51st entry still stands. The trigger-storm
sibling chain has now self-documented its own predicted
tail across three consecutive fires — sufficient evidence
that the self-suppress guard IS the right next fix
whenever the workspace-push meta-bug unblocks it.)

2026-11-17 ~20:15Z (job `cf8b0ec6`, pickem — the first NON-atlas /
NON-baseball-bingo fire of this pattern). pickem answered `/healthz`
200 with `{"ok":true,"db":true,"schema":3}` and `/api/charts` 200 both
locally AND via `https://pickem.chrispiserchia.com` (`/healthz` 200 in
3.9s, `/api/charts` 200 in 36.2s through the tunnel — slow but 200);
`last_healthy_at` at diagnosis = 20:13:48Z, age 82s — refreshed to
current by the time the probe ran. The real slip was ELEVEN DAYS long:
`healthcheck.log` and `healthcheck.out.log` gap 2026-11-06 22:45:30Z →
2026-11-17 19:38:18Z (11-day dormancy, almost certainly Mac
sleep/power — swing-watchdog's log line resumed in lockstep with the
same tick). The diagnose job was dispatched at 19:33:39Z, 5 minutes
BEFORE healthcheck-all's natural resume at 19:38:18Z, and
healthcheck-all self-resumed before this job's turn in the queue — no
inline kickstart needed. launchctl runs=1, pid 7606 since 19:33 local,
`last exit code = (never exited)`, no respawns. The uvicorn
Started/Shutting-down pairs in `project.pickem.err.log` are all
historical (from pre-11-17 deploys); the three trailing Started
entries without matching shutdowns correspond to kickstart -k kills
plus the current pid 7964 child under bash 7606. No action — service
self-recovered before this ran. Eighty-fourth recurrence; first on a
new slug, which reinforces the documented prevention stance: this
isn't per-project flaps, it's healthcheck-all cadence slip that fires
diagnose against whichever projects happen to be registered. The 11-day
slip is ~44x the previous longest (70 min); a server-side launchd
cadence guarantee (e.g. caffeinate wrapper or runner-side probe) now
has clearer cost-justification than the live-probe gate alone.

2026-11-17 ~20:27Z (job `5f86d3a2`, atlas diagnose — twin of the
pickem 84th recurrence from the SAME 2026-11-06 22:45:30Z →
2026-11-17 19:38:18Z 11-day healthcheck-all dormancy gap). Atlas
answered `/` HTTP 200 in 77ms on port 8791; `last_healthy_at` at
diagnosis was 2026-11-17T20:23:54Z (3m old, already refreshed by
natural ticks). All three atlas launchd processes stable — primary
PID 7597, pm-edge 10327, dash-scheduler 7589, all 54 min uptime
since the 19:33 boot. pm-edge's `last exit code = 1` is from the
boot-time crash (psycopg `FATAL: the database system is starting
up` in `project.atlas-pm-edge.err.log` — Postgres wasn't ready yet
when launchd started pm-edge; launchd KeepAlive restarted it, now
stable 53 min). No inline kickstart needed — healthcheck-all
self-resumed at 19:38:18Z and has run 10 ticks since
(`checked=5 healthy=5 failed=0` through 20:23:55Z). Eighty-fifth
recurrence — canonical sleep-throttled-cadence-slip; first time
we've seen the SAME 11-day slip produce twin diagnoses on
different slugs (pickem #84 + atlas #85), confirming the
"whichever projects happen to be registered" framing from the 84th
entry. Pre-existing app-level bugs still surfacing in
`project.atlas.err.log` (UUID cast `"AAPL"` → `assets.id` and
`stop_config_asset_fk` FK on DELETE — unrelated to healthcheck,
candidates for a future atlas-patch cycle). Live-probe gate still
un-landed; not re-dispatching a server-patch — workspace-push
meta-bug blocker per the 51st entry still stands. Reinforces the
84th entry's recommendation: a cadence-guarantee at the launchd
layer (caffeinate wrapper or runner-owned healthcheck tick) would
zero out this class of false positive even when the live-probe
gate is still blocked.

2026-12-05 ~15:17Z (fleet fire — six twin diagnoses enqueued at
10:17:46 EST within 40ms of each other: `content-forge` 41b678c7
[completed], `sportsbetting` f200c547, `pickem` 8577fb2b,
`baseball-bingo` 1e708cc4, `atlas` 3aaa912c, `moneymachine`
a3a5759f). Every registered non-static project fired — the
"whichever projects happen to be registered" framing from the 84th
entry taken to its limit. sportsbetting probed healthy at diagnosis
time: `/healthz` 200 (`age_hours=0.08`, `status=ok`), `/api/games/today`
200, web pid 1158 + scheduler pid 1149 both up 14m44s steady.
`last_healthy_at` for all six refreshed to 10:27:43 EST (~3 min old)
before this ran. `healthcheck-all.out.log` gap 2026-12-05T04:41:38Z
→ 2026-12-05T15:22:19Z (10h40m / ~128 missed 5-min ticks) — overnight
laptop sleep, the canonical throttle. Timer self-resumed at 15:22:19Z
and ticked again at 15:27:23Z + 15:27:44Z before this diagnose
started. No inline kickstart needed. Eighty-sixth recurrence — first
fleet-wide batch observed; strongly reinforces both the live-probe
gate (zeroes per-project waste) AND the launchd cadence guarantee
(prevents the batch in the first place) prescribed by entries 84-85.
Still NOT re-dispatching a `server-patch` for `events.py` — the
workspace-push meta-bug per the 51st entry remains the blocker.
The five sibling diagnoses still queued will reproduce this exact
finding; owner may want to cancel the queued batch to save spend.)

## Symptom: `atlas-daily-brief` fails with `error_max_turns: Reached maximum number of turns (14)` after `atlas-dash packet` errors

### Diagnostic
```bash
cd "$HOME/Library/Application Support/ai-server/projects/atlas"
set -a; source .env; set +a
dashboard/.venv/bin/atlas-dash packet
# → decimal.InvalidOperation from holdings.py:153 (portfolio_summary)
```

Audit log signature (see e.g. `ba92d4d4-08c5-4163-a1f2-b1a1768c4e35.jsonl`):
step 1's `atlas-dash chat-context --market` succeeds, step 1's `atlas-dash packet`
returns exit 1, then the session spends its remaining turns probing the atlas DB
schema (`\d holdings`, `\d portfolio_snapshots`, `\d assets`, …) trying to
reconstruct the packet by hand — hits `max_turns: 14` before authoring the brief.

### Root cause
Two things compound:
1. **`atlas-dash packet` bug** — `dashboard/atlas_dash/holdings.py:153` (and :157)
   does `val / total_value * Decimal("100")` guarded only by `total_value > 0`. A
   non-finite Decimal (NaN) in one asset class total sneaks past that guard and
   trips `decimal.InvalidOperation`. Live snapshot shows `total_value≈$156k`, so
   it's not zero — it's NaN or precision overflow in one of the per-class sums.
2. **Skill has no degraded path** — `skills/atlas-daily-brief/SKILL.md` treats
   `atlas-dash packet` as required. When it fails the model reasonably tries to
   reconstruct book state from raw SQL, but the 14-turn budget is sized for the
   happy path (3 gathers → author → save → summary).

### Fix
- Real fix: patch atlas in the dev clone (`~/Documents/repos/atlas`) — filter
  non-finite Decimals from `priced` in `portfolio_summary()` (and add `.is_finite()`
  alongside `> 0` guards at `holdings.py:88, 153, 157`). Deploy via
  `/task redeploy atlas`. Dispatched as app-patch job on 2026-08-04.
- Skill hardening (follow-up): teach `atlas-daily-brief` to degrade gracefully
  when `packet` fails — read `portfolio_snapshots` (schema:
  `ts, total_value, total_cost, source`) for yesterday's totals and mark the
  brief's Book line as "(fallback from snapshot, packet failed)". Prevents
  every future packet regression from silently killing the pre-open read.

### Prevention
Any atlas CLI subcommand the daily-brief skill depends on should have a
graceful-fallback branch in the skill AND a golden test in the dashboard
package. NaN/inf Decimals are a recurring hazard for finance code — filter
them at the boundary (`valued_holdings`) rather than defending every consumer.

## Symptom: job status `completed` but the session's work is unfinished — summary ends with "API Error: Stream idle timeout - partial response received"; nothing was pushed; workspace already cleaned

### Diagnose

```bash
tail -c 500 volumes/audit_log/<job_id>*.summary.md   # ends mid-work with the stream error
git -C <project dev repo> log --oneline -3            # no push from the session
```

### Root cause

An SDK stream idle timeout mid-session ends the response stream, but the
session has already produced final-text chunks, so `_run_in_process` returns
them and the job completes "successfully" — no exception, no TASK_COMPLETE
marker, no escalation (the timeout-escalation fix of 2026-08-07 covers
`asyncio.TimeoutError` session ceilings, not mid-stream API idle timeouts).
Because the job is `completed`, the workspace clone is cleaned and any
unpushed commits inside it are lost. First seen: `1ff5ec9a` (2026-08-11,
atlas-momo-research cycle 2, ~19 min in).

### Fix

Re-dispatch the job — workspace-tier sessions push at the end, so a partial
run loses only its own work, never corrupts the canonical. Before
re-dispatching, check whether the partial session DISCOVERED anything that
should be fixed first (1ff5ec9a found a red test gate; the re-run would have
hit it again).

Structural follow-up (open): the runner could treat a final text ending in
`API Error: Stream idle timeout` with no lifecycle marker as a failure so
escalation + workspace retention kick in. Candidate: `_run_in_process` or
`extract_text_events` marker-absence heuristic in `runner/session.py`.

## Symptom: a hand-queued job sits in `status='queued'` forever; runner log says `malformed job_id in queue`

**Seen:** 2026-08-17, dispatching an `atlas-redeploy` by hand.

**Cause.** `psql -tAc "INSERT ... RETURNING id"` prints **two** lines: the returned
id AND the command tag `INSERT 0 1`. Capturing it with `$(...)` and stripping only
spaces leaves the tag glued on, so the value pushed to Redis is
`8a2b9326-...\nINSERT01`. The runner reads it, fails to parse a UUID, logs
`malformed job_id in queue` and drops it. The DB row is fine and stays `queued`
forever, which reads as "the runner is wedged" when nothing is wrong with it.

**Fix.** Strip all whitespace, not just spaces, and take the first line:

```bash
JOB_ID=$(psql assistant -tAc "INSERT ... RETURNING id;" | head -1 | tr -d '[:space:]')
```

Or split the operations: `INSERT` first, then `SELECT id FROM jobs WHERE ...` to read
it back — `SELECT` has no command tag in `-tA` mode.

**Recovering a stuck job.** The row is intact; just re-queue it. No need to
re-insert (a second row would deploy twice):

```bash
JOB_ID=$(psql assistant -tAc "SELECT id FROM jobs WHERE kind='<kind>' AND status='queued' ORDER BY created_at DESC LIMIT 1" | tr -d '[:space:]')
redis-cli rpush jobs:queue "$JOB_ID"
```

**Note the runner behaved correctly** — it rejected the malformed id and logged it
rather than crashing or half-running. The only defect is on the dispatch side, and
the diagnostic is in `volumes/logs/runner.out.log` in the **production** checkout
(`~/Library/Application Support/ai-server`), not the dev repo's `runner.log`, which
is stale.

## Symptom: a Python venv under `~/Documents` intermittently loses its editable installs — `ModuleNotFoundError` from console scripts, while `python -c "import pkg"` works from inside the package directory

**Root cause (found 2026-08-18, atlas valuation build):** a sync daemon
watching `~/Documents` re-flags files inside `.venv/` with the macOS
`UF_HIDDEN` file flag (see it with `ls -lO`), and CPython >= 3.12.9's
`site.py` **silently skips hidden `.pth` files** — so editable-install
finders never load. The cwd masks it when you test from inside the package
dir (cwd is on `sys.path`), which is why it looks intermittent.
`chflags nohidden` is reverted by the daemon within seconds; `pip install -e`
again only works until the next re-flag pass.

**Durable fix:** drop a `sitecustomize.py` into the venv's `site-packages`
that re-processes any hidden `.pth` files — `site.py` imports
`sitecustomize` through the normal import system, which ignores the flag.
Atlas ships this as `scripts/install-venv-sitecustomize.sh` (run it after
recreating any atlas venv); copy that pattern for any other venv that must
live under `~/Documents`. Venvs outside `~/Documents` (e.g. the production
checkout under `~/Library/Application Support`) are unaffected.

**First recorded:** atlas `docs/DEVELOPMENT.md` gotcha 2026-08-10
("editable installs die silently"), root-caused 2026-08-18.

## Symptom: a scheduled job's Telegram summary looks normal and `jobs.status='completed'`, but the skill produced no output — no commit, no scorecard entry, half a checklist done

Two documented faces of one class ("terminal-but-recorded-completed"), both first
seen on `atlas-evaluate`:

1. **API-terminal banner (2026-08-17, job 143c8cfb)** — the session died on
   `API Error: 529 Overloaded` after ~200s with all-zero usage; the banner text
   became the summary and the job recorded `completed`. `escalation.on_failure`
   never fired and `schedules.last_run_at` read healthy — the atlas governor was
   silently dark for 10 days. FIXED 2026-08-21 (`cf00b8b`, merged `64de48c`):
   `src/runner/session.py` reclassifies banner-with-zero-usage sessions as
   FAILED (`error_category="quota"`, label only). Regression:
   `tests/test_api_terminal.py`.
2. **Mid-checklist clean stop (2026-08-21 job 75b30b8b, again 2026-08-22 job
   a15b3165)** — the session ended cleanly right after a tool result, ~80-82
   tool calls in, with real usage and no final message; recorded `completed`.
   Both runs were atlas-evaluate (`max_turns: 60`) and both stopped at the
   same ~80-tool-call mark far below any wall-clock limit — consistent with
   the turn ceiling being exhausted WITHOUT the SDK surfacing
   `error_max_turns` (contrast the 2026-08-04 daily-brief failure, which did
   surface it and was correctly recorded failed). Mitigated by raising
   atlas-evaluate to `max_turns: 120` (2026-08-22). Not covered by the
   `cf00b8b` classifier (deliberately — real usage disqualifies). Open
   runner follow-up: treat a clean end whose last event is a tool result
   (no final assistant text) as suspect — flag or fail it.

### Fix
For an affected job: check the real artifacts (for atlas-evaluate: SCORECARD/
BACKLOG commits, `data_gaps` transitions), then re-enqueue with the remaining
work spelled out in the description.

### Prevention
Job status is not proof of output. Watchdogs must check artifacts:
`atlas-manager` (2026-08-21) now cross-checks the governor's summary shape AND
`evaluation/SCORECARD.md` commit age. A general acceptance check for
schedule-born jobs (the `_evaluate` gate only covers task-linked jobs) is the
open follow-up.

## Symptom: a `--model=codex/...` job (or a schedule carrying `{"model": "codex/..."}`) fails at once with `error_category=provider_refused` — no clone, no process, no DM summary

### Diagnostic

```bash
grep -E '"kind": "(provider_selected|provider_refused)"' volumes/audit_log/<job_id>.jsonl
grep -E '^ROUTER_(PROVIDERS_ENABLED|CODE_SERVER_PROVIDERS)=' "$HOME/Library/Application Support/ai-server/.env"
```

### Root cause

Every model id is resolved through `src/registry/models.py` against
`models.yml` and the lane rules in `src/runner/session.py` BEFORE the deploy
gate and the workspace clone (T1/T4/T5, 2026-10-21). The refusal is fail-closed
(C12) and terminal: `provider_refused{provider, model, raw, reason}` +
`job_failed error_category=provider_refused`, no escalation. The `reason`
field is one of:

| `reason` starts with | meaning | what to do |
|---|---|---|
| `unknown provider '…'` / `unknown model '…' for provider '…'` / `empty model id` | the id is not in `models.yml` (a bare `gpt-6-luna` is `anthropic/gpt-6-luna` and unknown — write `codex/gpt-6-luna`) | fix the flag / skill `model:` / schedule payload; add the id to `models.yml` only if the vendor doc confirms it |
| `provider 'codex' is not enabled (ROUTER_PROVIDERS_ENABLED='anthropic')` | the default — the slice ships dark | owner flips `ROUTER_PROVIDERS_ENABLED=anthropic,codex` in prod `.env` + restarts runner and bot (plan §7.1); until then this is correct behaviour |
| `no executor for provider '…' in this runner` | `models.yml` names an `executor:` this build has no module for | deploy the build that carries it; never edit `models.yml` to point at another executor |
| `isolation tier '…': non-Anthropic executors run on the 'workspace' tier only` | the skill is `isolation: host`/`none` | pin the skill to Anthropic or make it workspace-isolated |
| `skill '…' declares subagents (…)` / `skill '…' needs MCP (…)` | capability the Codex lane does not have | run on Anthropic |
| `skill '…' is in the code-server set; provider 'codex' is not in ROUTER_CODE_SERVER_PROVIDERS` | D-A: `server-patch`, `server-deploy`, `new-skill`, `deploy-director`, `atlas-redeploy`, `project-redeploy` are Anthropic-only | expected; lifting it is plan §7.4–7.6, owner-only |
| `job has no project slug, so its canonical is the server root` / `canonical … is the server root` / `… inside the server root but not a project` | D-A by path (T5 review): a generic task, a router miss or a missing project dir resolves to THIS repo | give the job a project (`/task <slug>: …` or a project-scoped skill), or run it on Anthropic |
| `payload model override to 'codex/…' on a job from 'schedule:…'`: skill pins … | a non-owner origin (schedule, dispatch MCP, event) may not override an Anthropic-pinned skill | pin `model: codex/<id>` in the skill's frontmatter, or schedule an unpinned skill (runner GOTCHAS) |
| `the codex lane needs a git canonical for the pre-push review gate` | the project is a copied (non-git) canonical | run on Anthropic; the gate diffs a clone |

### Fix

Per the table. For the web dropdown and `/task --model=`, the same resolution
runs at submit time (HTTP 422 / a reply naming the reason), so a job that got
as far as `provider_refused` came from a schedule payload or a stale client.

### Prevention

`tests/test_models_registry.py` resolves every skill frontmatter and escalation
target; `tests/test_provider_dispatch.py` covers each lane rule. Add the case
there before changing a rule.

## Symptom: a `codex/...` job fails with `terminal_reason=api_error` and the audit log shows an `executor_error` whose message starts with `CodexNotFound:` — "codex not found"

### Diagnostic

```bash
grep -E '"kind": "(executor_started|executor_error)"' volumes/audit_log/<job_id>.jsonl
grep '^CODEX_BIN=' "$HOME/Library/Application Support/ai-server/.env"
ls -l /Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex; which codex
```

### Root cause

`executors.codex_cli.discover_binary` tries, in order: `settings.codex_bin`
(`CODEX_BIN`) → `shutil.which("codex")` → the ChatGPT.app bundle
`/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex`. A
configured `CODEX_BIN` that does not exist is `CodexNotFound` outright — it
never falls through to PATH (fail closed). Launchd's PATH is frozen, so on
prod the bundle path is the realistic default and `which codex` in a shell
proves nothing about the runner. The error is terminal on the lane
(`ExecutorFailed(..., "api_error")`), never escalated to Anthropic.

### Fix

Set `CODEX_BIN=/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex`
(or wherever `codex --version` answers) in prod `.env`, or leave it empty and
make sure the ChatGPT app is installed; restart the runner. Requeue the job.

### Prevention

`tests/test_codex_executor.py` pins the discovery order. Do not symlink the
bundle binary onto PATH for launchd — a ChatGPT app update moves it; the
executor already knows the bundle path.

## Symptom: a `codex/...` job sits in `running` with an `executor_started` event and nothing after it until `terminal_reason=timeout` — `codex exec` hangs

### Diagnostic

```bash
ps -o pid,ppid,etime,command -ax | grep -E 'codex(-cli)? exec' | grep -v grep
grep -c '"kind": "' volumes/audit_log/<job_id>.jsonl     # only job_started + executor_started?
```

### Root cause

`codex exec` reads a piped **stdin** as additional instructions and blocks
until EOF (the 2026-10-21 probe hung 90 s). The executor always spawns with
`stdin=DEVNULL` (plan §4d), so a hang from the runner means something is
wrapping the invocation — or the hang is a hand-run `codex exec` from a shell
without `</dev/null`. The second hang class
is the first turn itself: a slow or rate-limited first turn can show no events
for minutes before `turn.failed` → `rate_limited` (the recorded fixtures carry
no retry events; T10 measures this on the Free plan). The runner's
ceiling still applies — `main`'s `wait_for` fires `terminal_reason=timeout`
on the lane, `session.interrupt` → `codex_cli.interrupt` sends SIGTERM then
SIGKILL after 1.5 s (INV-8), the job is NOT escalated to Anthropic.

### Fix

Kill the stray process if the runner's SIGKILL missed it (`kill -9 <pid>`).
Reproduce by hand with the exact argv from `executor_started` and
`</dev/null`; if it completes, the hang was stdin. Requeue the job.

### Prevention

Never add a stdin feed to `build_argv`'s spawn; `tests/test_codex_executor.py`
asserts `stdin=DEVNULL`. For `CODEX_RUN_AS_USER` (not yet usable, plan §6
D-C), the sudoers rule must not use `requiretty`.

## Symptom: every `codex/...` job fails with `terminal_reason=auth_expired` (`executor_error` message mentions 401 / "log in" / refresh_token)

### Diagnostic

```bash
grep -E '"kind": "executor_error"' volumes/audit_log/<job_id>.jsonl | tail -1
CODEX_HOME="${CODEX_HOME:-$HOME/.codex}" /Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex login status
```

### Root cause

The ChatGPT login in `auth.json` (under `CODEX_HOME`, default `~/.codex`)
has expired or its refresh token was rotated out from under the runner —
the usual cause is a second `codex` process (the owner's own terminal, the
ChatGPT app) refreshing the same `auth.json` — or two Codex JOBS running at
once: plan §4f assumes one stream per login; since the 2026-10-21
whole-branch review `session._run_executor` enforces it with a per-executor
slot (`EXECUTOR_CONCURRENCY["codex_cli"] = 1`; a queued second job audits
`executor_slot_wait` and runs after the first), so two Codex JOBS can no
longer race the refresh token — a second `codex` PROCESS outside the runner
still can. The
executor classifies 401 / "login" / `refresh_token` / "unauthorized" as
`auth_expired`; it is terminal on the lane and never escalated.

### Fix

Owner-only (auth config, never a job): re-login into the home the runner
uses —

```bash
CODEX_HOME="<the CODEX_HOME from prod .env, or ~/.codex>" \
  /Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex login --device-auth
```

then requeue. If the owner's interactive `codex` shares that home, provision
the dedicated stream home (plan §7.2) so the two never contend.

### Prevention

Keep `CODEX_HOME` pointed at a stream home no human session uses. Until a
per-provider concurrency cap lands (plan §6 residual, 2026-10-21), do not
schedule two Codex routines in the same window and do not `/task` a second
Codex job while one is running. The T10 canary asserts a working login before
any scheduled routine is pinned to the lane.

## Symptom: a `codex/...` job stays `queued` and the audit log shows repeated `job_held{provider: "codex", reason, until}` while Anthropic jobs run normally

### Diagnostic

```bash
redis-cli GET quota:provider:codex:paused_until; redis-cli GET quota:provider:codex:last_reason
grep -E '"kind": "(job_held|job_requeued_for_quota)"' volumes/audit_log/<job_id>.jsonl
```

### Root cause

A previous Codex job hit `rate_limited` (Free-plan 429 / "slow_down" / usage
limit). Per T6, that pauses ONLY the Codex lane
(`quota:provider:codex:paused_until`, `QUOTA_PAUSE_MINUTES` ahead — the
stream carries no reset time) and LPUSHes the hit job to the front; every
later Codex job is held inside the fetch transaction, never marked running,
and RPUSHed to the TAIL after ≤ 30 s (plan §4g — the documented exception to
INV-12's front requeue). `job_held` is written once per (job, pause window).
The global `quota:paused_until` is never touched by this path.

### Fix

Wait for `until`, or `/resume codex` in Telegram (lifts the lane; bare
`/resume` still lifts only the Anthropic/global pause). `/status` lists each
paused lane; `GET /api/quota` carries a `providers` map.

### Prevention

Measure the Free plan's rate-limit rate on the canary (plan §7.3, §8) before
scheduling more than one Codex routine; the Plus tier decision rests on it.

## Symptom: a `codex/...` job fails with `Review blocked: pre-push review gate returned changes_requested|blocker|error` (error_category `review_blocked`)

### Diagnostic

```bash
grep -E '"kind": "(merge_gate_verdict|code_review_done|workspace_published)"' volumes/audit_log/<job_id>.jsonl
ls volumes/workspaces/ | grep <job8>      # the clone is KEPT with the un-pushed diff
```

### Root cause

Every non-Anthropic (Codex) job's clone diff is reviewed by the fixed
Anthropic reviewer BEFORE the runner commits and pushes (T5, 2026-10-21;
INV-21(c)). Anything but LGTM — including a reviewer timeout (600 s, counted
as `changes_requested`) or `error` (the reviewer could not run) — fails the
job on the lane: nothing is committed, pushed or ff-synced, no escalation,
`jobs.review_outcome` carries the verdict. There is no switch to bypass it.

### Fix

Read `code_review_done.review_text` in the audit log for the findings. Either
re-run the job with the findings in the description, or finish the work from
the kept clone yourself (`git -C volumes/workspaces/<job8>-<name> diff`). A
`workspace_published{ok:false}` after an LGTM is a different case
(`error_category=publish_failed`, review round 1): the push was rejected
(remote moved) — `git pull --rebase && git push` from the clone, see runner
GOTCHAS. A `merge_gate_refused{reason=denied_path, paths}` with NO
`code_review_done` means the diff touched a denied path (`.claude/`,
`.codex/`, `.git*`/`.github/`, `AGENTS.md`, `CLAUDE.md`, `.mcp.json`) and
was refused before any reviewer ran — make that edit on an Anthropic lane.
A `provider_refused` whose reason names **D-A** means the job's canonical
resolved to the server root (no project slug / missing project dir): Codex
may not write to this repo unless `ROUTER_CODE_SERVER_PROVIDERS` lists it.

### Prevention

Pin smaller tasks to the Codex lane; the gate is one Anthropic session's
judgement over the whole diff, and a 50k-char diff is truncated for review.

## Adding entries to this file
## Symptom: `atlas-momo-research` hits `session_timeout` at 60 min while the engineer probe is still running

### Diagnostic

```bash
# Confirm the parent hit the ceiling with a background bash still writing:
grep -c "session_timeout" volumes/audit_log/<job_id>.jsonl
grep -o '"tool_name": "[^"]*"' volumes/audit_log/<job_id>.jsonl | sort | uniq -c
# Grep the last tool_use to see WHICH stage the parent was busy-waiting on:
tail -50 volumes/audit_log/<job_id>.jsonl | grep -o '"description": "[^"]*"'
```

Signal: the audit log ends with `Bash` `until [ wc -l < ...engineer.output ] -gt N; do sleep 20; done`
polling loops. That's the parent waiting on the H010-family classifier.

### Root cause (diagnosed 2026-08-27, job `44d1bc6b`)

The atlas-momo-research fleet-workflow-in-one-session shape hits the 60-min
ceiling as soon as the engineer stage runs a per-row EDGAR probe over the
full sealed 315-symbol frame. In `44d1bc6b`, the engineer classifier had
completed 264/315 rows (~84%) at ~7 rows/min when the runner tripped
`session_timeout_seconds: 3600` at `src/runner/main.py:478`. The instrument
fixes required by H010 (uncap `MAX_POST_DOCS`, family-equality class match,
newest-first post-effective sort) increased per-row work above the H009
baseline that fit inside the 30-min ceiling → 60-min bump of 2026-08-21.

The failure mode is the "remaining open mitigation" documented in the skill's
own gotchas (`skills/atlas-momo-research/SKILL.md`, session-ceiling
collision section): the fleet workflow (analyst → documentarian → engineer →
validator → risk → documentarian) plus PROTOCOL.md reads eat >20 min before
the engineer stage begins, and a full-frame probe eats the rest.

### Fix (not auto-applied — see Prevention for the durable path)

**Do NOT keep bumping `session_timeout_seconds`.** The runner caps at 5400
(`SESSION_TIMEOUT_CAP_SECONDS`) — only 30 more minutes — and the skill
explicitly forbids that path in favour of the child-job split. The immediate
recovery is:

- Verify the workspace clone was cleaned (`ls volumes/workspaces | grep 44d1bc6b`).
  If present, inspect for partial engineer output (`momentum/evaluation/runs/H010/`)
  before it's reaped.
- Do NOT auto-redispatch: the H010 probe under the current shape will
  repeat the timeout. A human decision is needed on the split (below) or on
  parallelizing the probe.

### Prevention (durable, requires skill refactor)

Split the atlas-momo-research cycle into per-stage child jobs with resume
state in `momentum/evaluation/runs/HNNN/state.json` — the exact mitigation
the skill's own gotcha names. Two independent knobs:

1. **Split**: `atlas-momo-research` becomes the analyst+documentarian
   orchestrator; engineer, validator, risk, and closeout dispatch as their
   own `atlas-momo-<stage>` jobs, each with a fresh session budget.
2. **Speed**: parallelize the H010 classifier (concurrent EDGAR fetches)
   under a rate limit — smaller change, keeps single-session pattern
   viable in mechanics/IEX-observe mode.

Both are medium-risk skill/orchestration changes; neither is a `server-patch`.



When you hit a new failure, append a section here in this shape:

```markdown
## Symptom: a Codex job's audit log shows fewer `tool_use` events than commands the agent says it ran (or none for a command it reports as "blocked")

### Diagnostic

```bash
grep -c '"kind": "tool_use"' volumes/audit_log/<job_id>.jsonl
grep '"kind": "text"' volumes/audit_log/<job_id>.jsonl | grep -iE 'not permitted|blocked|denied'
```

### Root cause

codex-cli 0.162.0-alpha.17.2 emits no `command_execution` item for a
command the Seatbelt sandbox denies (`workspace-write` → a write outside the
clone, or any network call): the command runs, fails with "Operation not
permitted", and only the agent's own `agent_message` may mention it
(recorded 2026-10-21 by the T10 canary — `tests/fixtures/codex/
sandbox_denied.jsonl`). The denial itself holds; the audit log under-reports
the ATTEMPT.

### Fix

Nothing to repair in the job. Read the agent's text events for the attempt,
and treat the pre-push gate's diff (`merge_gate_verdict`, the reviewed
commit in the kept clone) as the evidence of what the job actually changed.

### Prevention

Re-run `scripts/codex-canary.sh` after a Codex CLI upgrade; if the denied
`touch` starts appearing as `tool_use`/`tool_result`, update the fixture and
drop this entry. Plan §6 (T10 residual) tracks it.

## Symptom: <what the user sees>

### Diagnostic
<exact commands to run>

### Root cause
<what's actually happening>

### Fix
<exact commands>

### Prevention
<if applicable — what to change in skill/code/config to stop the class of issue>
```

This is exactly the GOTCHAS.md pattern but for system-level failures. If the
issue is scoped to one module, append to that module's `.context/modules/<x>/skills/GOTCHAS.md`
instead.

## Symptom: no completion/failure DM for a job, or a task card never arrives — the `notifications` outbox checklist (2026-10-21)

### Diagnostic

```bash
# 1. Which mode is the bot in? The switch is the bot's (D-P1-10); unset = on (default True since A6).
grep -E '^NOTIFY_OUTBOX=' .env || echo "NOTIFY_OUTBOX unset -> outbox on"
grep "outbox" volumes/logs/bot.log | tail -5

# 2. Was a row written at all? The runner writes one on every job terminal and every task card.
psql assistant -c "SELECT id, notice_kind, status, attempts, last_error, next_attempt_at, sent_at, target FROM notifications WHERE subject_id = '<job_or_task_id>' ORDER BY created_at DESC;"
grep -E '"kind": "notice_(queued|sent|failed)"' volumes/audit_log/<job_id>.jsonl

# 3. Are pending rows piling up? (bot down or the listener dead)
psql assistant -c "SELECT status, count(*), min(created_at) FROM notifications GROUP BY 1 ORDER BY 1;"

# 4. Out-of-band alerts (healthcheck-all.sh / schedule-monitor.sh) write their row as sent/failed, never pending.
tail -20 volumes/logs/healthcheck.log volumes/logs/schedule-monitor.log
```

### Root cause

Read the row's `status`:

- **no row** — the runner's `enqueue_notice` insert failed (`notice_queued` absent from the job's audit log; the runner log has the SQL error) or the card was not eligible (`should_notify_job`: `_`-prefixed kinds never DM; a completion DMs only when the job has no task and its `origin_channel` is telegram/web/cli — task completions go through the task card instead).
- **`pending` and ageing** — the bot is down or its listener died; the poll is 30 s.
- **`sending` older than 5 min** — a drainer died mid-send; `release_stuck_sending()` runs at bot start and before every drain (≤ 30 s after the 5-min lease expires; `python -m src.notify drain` does it too), so the row is re-sent (at-least-once: a kill between the Telegram call and `mark_sent` yields one duplicate DM).
- **no row, and the sender was an OLD-code runner during a deploy window** — `server-deploy` kickstarts the bot first and the runner ~20 s after the deploy session ends; on the deploy that turned `NOTIFY_OUTBOX` on, every card the old runner published in that window (the deploy's own completion card included) went to the legacy channels the new bot ignores. Expected once; `/status <prefix>` has the summary.
- **`failed`, `attempts = 5`** — Telegram rejected it five times; `last_error` is token-free by construction. A 400 usually means a bad `target` chat or a 4096-char overflow.
- **`skipped`, `last_error = legacy_mode`** — the switch was OFF: the legacy `jobs:done` / `tasks:notify` renderer was responsible, and that one keys on the in-process `_job_to_chat` map (lost on a bot restart) or the task's `chat_id`.
- **`sent`, nothing on the phone** — look at `target`: telegram-born jobs DM their origin chat, everything else (web, cli, scheduler, system) the owner's first `TELEGRAM_ALLOWED_CHAT_IDS` entry.

### Fix

```bash
# bot down / listener dead — pending rows drain on the next poll (<= 30 s)
launchctl kickstart -k gui/$(id -u)/com.assistant.bot
# manual drain without the bot (project root, venv python; mirrors the bot's legacy_mode)
python -m src.notify drain

# failed at max attempts — fix the cause, then re-arm the row
psql assistant -c "UPDATE notifications SET status = 'pending', attempts = 0, next_attempt_at = NULL WHERE id = '<id>';"
```

Switch off on purpose (`NOTIFY_OUTBOX=0`): job/task rows are `skipped` by design and only the ops kinds (`ops_alert`, `quota_paused`/`quota_resumed`, `schedule_deferred`, …) are delivered by the listener. Flip it back and kickstart the **bot only** — the runner never reads it.

Out-of-band alerts never depend on the bot: `notify_send` / `send_dm` → `"$VENV_PY" -m src.notify send` (direct HTTP + a `sent`/`failed` row) → raw-curl fallback. A `WARN … alerts fall back to curl` line in `healthcheck.log` means the curl path ran and no history row exists: check that `pipenv --venv` resolves from the project root (or that the timer plist exports `VENV_PY`).

### Prevention

`tests/test_notify_bot.py::TestDrainOutbox::test_pending_rows_survive_listener_restart` pins the poll; `tests/test_notify_runner_hooks.py` pins that the runner always writes the row; `tests/test_scripts_syntax.py` pins the alerters' notify-first order and the `pipenv run` ban under launchd.

## Symptom: an Anthropic job fails with `unrecognized_model: silent empty success` (terminal_reason `unrecognized_model`, audit kind `job_result_rejected`) — 2026-10-21

### Diagnostic

```bash
psql assistant -c "SELECT id, resolved_model, model_served, terminal_reason, input_tokens, output_tokens, num_turns, duration_api_ms FROM jobs WHERE id = '<job_id>';"
grep -E '"kind": "(job_result_rejected|api_retry|job_failed)"' volumes/audit_log/<job_id>.jsonl
# the ResultMessage the session saw: usage / model_usage / result text
grep -E '"kind": "job_completed"' volumes/audit_log/<job_id>.jsonl | tail -1
```

### Root cause

B3's `served_model_violation` (`src/runner/result_capture.py`) rejects a `ResultMessage` whose `model_usage` does not contain the requested family **and** whose body is the silent-empty signature: no result text, all-zero usage, zero API time. The SDK produces that shape when the CLI accepted the request but never served a model — an unrecognised or retired model id (the Haiku 4.5 retirement class), a bare alias the CLI could not resolve, or an API path that returned nothing. Before B3 that job was recorded `completed` with an empty result; now it fails with `terminal_reason="unrecognized_model"` and the `job_result_rejected{reason, detail, requested_model}` audit record. All-zero usage WITH real text (a short chat answer) is **not** rejected, and a bare alias such as `sonnet` is accepted inside the served id.

### Fix

```bash
# 1. Is the requested id still real? (registry first, then the vendor doc)
grep -n '<model_id>' registry/models.yml docs/research/llm-landscape-2026-09/claude-anthropic.md
# 2. If a skill pins a retired id, re-pin it (scripts/lint_docs.py check_model_pins) and relaunch the job.
# 3. If the id is current and model_usage was empty, re-run once; a repeat is a vendor-side outage —
#    check the api_retry records and `rate_limit_status` in the same audit log, then /status.
```

### Prevention

`tests/test_result_capture.py::TestServedModel` pins the rejection and its two "not rejected" shapes (`test_zero_usage_with_text_and_api_duration_is_ok`, `test_bare_alias_request_is_not_rejected`); `check_model_pins` in the lint gate keeps skill pins on live ids.

## Symptom: a Monday DM "cost-reconcile: 5-minute cache writes present — possible usage-credit overflow" (or "weekly run failed / did NOT run") — 2026-10-21

### Diagnostic

```bash
tail -60 volumes/logs/cost-reconcile.log          # the two window blocks, computed-vs-SDK, the DB leg, the seed, `run rc=`
launchctl list | grep cost-reconcile              # the timer exists (install-launchd.sh installs it; Mon 07:30)
# re-run by hand from the project root with the venv python (never `pipenv run` under launchd; by hand it is fine).
# No `--seed-lane-budgets` here on purpose: from the dev checkout its bare form resolves under settings.server_root,
# which is PRODUCTION's volumes/ tree — pass an explicit PATH if you need the seed from dev.
PIPENV_DONT_LOAD_ENV=1 SERVER_ROOT="$PWD" pipenv run python scripts/cost-reconcile.py --windows 30,7 --db
```

### Root cause

`scripts/cost-reconcile.py` exits **1** when any window's `cw_5m` total is non-zero: a 5-minute cache write on this account means the prompt-cache TTL dropped from 1 h to 5 m, which is the usage-credits (metered spend) signature of spec §2.8 — the subscription writes 100 % of cache at the 1-h TTL. The wrapper turns that exit code into the DM, and **rc=1 is reserved for it**: the CLI catches a failing `--db` leg (Postgres down, DSN wrong, a pre-008 schema if the deploy order slipped) and any unexpected exception and exits **3** with a `DB leg failed: <ExcType>: <msg>` / `cost-reconcile failed: …` line plus the traceback on stderr (= the log), so a DB outage is never DM'd as "check claude.ai billing". "weekly run failed (rc=N)" is that rc=3, or rc=2 (the audit dir does not exist); "did NOT run" means no usable venv python was found (`FATAL` line in the log).

### Fix

```bash
# rc=1: check claude.ai billing / usage credits BEFORE anything else; then find the 5-m jobs:
grep -l '"ephemeral_5m_input_tokens": [1-9]' volumes/audit_log/*.jsonl | head
# rc=3 (the --db leg / an unexpected crash): grep 'failed:' volumes/logs/cost-reconcile.log, then run the --db leg by hand (above).
# rc=2: the audit dir does not exist — check SERVER_ROOT / --audit-dir.
# FATAL: `pipenv --venv` must resolve from the project root, or export VENV_PY in the timer plist.
```

A computed-vs-SDK divergence (the `delta` / `implied cw $/M` columns) is a **finding, not a failure** — it is recorded in the re-cut plan's §8 with the implied rate and is never "fixed" by changing `pricing.py` to match the CLI.

### Prevention

`tests/test_pricing.py::TestCli` pins the exit codes and the JSON shape; `tests/test_scripts_syntax.py` pins the timer's interval, the wrapper's argv, the cd-first venv resolution and the notify-first alert path.

## Symptom: `backup.log` says `offsite SKIP` / `seal SKIP` / `atlas dump SKIP`, or `scripts/restore-drill.sh` prints `WARN` lines (or `FAIL`) — 2026-10-21

### Diagnostic

```bash
tail -12 volumes/logs/backup.log                 # one line per step: atlas dump, sealed secrets, offsite, prune, backup
ls -lt volumes/backups | head -5                 # backup-<date>.tar.gz nightly + atlas-<date>.dump (up to 8 kept)
rclone listremotes                               # must print `r2:` for the off-site leg
ls -l ~/.config/ai-server/backup-seal.key        # must exist, mode 600, for the seal leg
bash scripts/restore-drill.sh                    # on PROD only (dev's volumes/backups is empty); PASS/WARN/FAIL per leg
```

### Root cause

Each `SKIP` / `WARN` is an owner step from `docs/runbooks/2026-10-21-phase1-ops-hygiene.md` not done yet, by design never fatal (C1, D-P1-6): `offsite SKIP (rclone or r2: remote not configured)` = no `rclone` remote named `r2` (runbook §2; prod had zero remotes on 2026-10-21, 100 nightly SKIPs); `seal SKIP (no key at …)` = no seal key (§3) — the tarball then carries no `secrets.tar.enc`, and the drill prints `WARN no sealed secrets in this backup`; `WARN sealed bundle present but no seal key` = the backup ran with a key the drill cannot see (`BACKUP_SEAL_KEY`, or a different `$HOME`); `atlas dump SKIP (no atlas database)` = `pg_database` has no `atlas` row on this cluster; `WARN sealed secrets PARTIAL (missing: …)` = a source (`env`, `atlas.env`, `cloudflared`) was unreadable when the backup ran — the bundle was still sealed with what was found (the drill then prints `WARN sealed bundle lacks …`; fix `ATLAS_ENV` / `~/.cloudflared`); the drill's `WARN atlas dump absent` = no `atlas-*.dump` in `volumes/backups` yet (first night after the deploy, or the dump is older than 7 days and the nightly has been failing — check for `WARN atlas dump failed`). A drill `FAIL` is real: `FAIL assistant restore` (the `db.sql` will not load or has 0 `jobs` rows), `FAIL atlas restore` (the `-Fc` dump will not `pg_restore`), `FAIL cannot unseal` (a present key is the wrong one — the bundle was sealed with another key), `FAIL no backup tarball`.

### Fix

```bash
# offsite SKIP → runbook §2 (bucket + token + `rclone config` remote `r2`), then:
bash scripts/backup.sh && tail -4 volumes/logs/backup.log      # offsite OK + offsite prune OK
# seal SKIP → runbook §3 (seal key + password-manager copy), then the same backup run → `sealed secrets OK`
# drill WARN → re-run after §2/§3; drill FAIL → read the leg's line, fix, re-run:
BACKUP_SEAL_KEY=~/.config/ai-server/backup-seal.key bash scripts/restore-drill.sh
# the drill's throwaway DBs are dropped on exit; if one survives a kill -9:
dropdb --if-exists restore_drill_assistant; dropdb --if-exists restore_drill_atlas
```

### Prevention

`tests/test_scripts_syntax.py` pins the backup script's dump/seal/retention lines and drives `restore-drill.sh` end to end with fake pg tools (`TestRestoreDrill`); the runbook's §9 table says which measurement goes where. `server-upkeep` still alerts when the newest remote object is > 48 h old — once the `r2` remote exists, that alert is the off-site watchdog.

## Symptom: a schedule row stops running and the owner gets `⏸ <name> deferred — <path>/.env lacks <KEY>; defers until provisioned` — schedule deferred (provisioning_gap), 2026-10-21

### Diagnostic

```bash
# the row's own stream (a SUBDIRECTORY — never under volumes/audit_log/<job_id>.jsonl)
tail -5 "volumes/audit_log/schedules/$(psql assistant -Atc "SELECT id FROM schedules WHERE name='<name>'").jsonl"
grep -h '"kind": "schedule_deferred"' volumes/audit_log/schedules/*.jsonl | tail      # fleet-wide
psql assistant -c "SELECT name, job_payload->'env_required', last_run_at, next_run_at FROM schedules WHERE name='<name>';"
redis-cli KEYS 'schedule:gap_notified:*'          # the one-DM-per-project-per-day claims
```

`/status` in Telegram lists every row deferred at its latest slot
(`⏸ deferred: <name> (provisioning_gap: KEY)`); the Sunday adherence summary
shows it as `DEFERRED`, not `DARK`; `schedule-monitor.sh` counts the last 24 h.

### Root cause

The scheduler's D1 pre-check (`src/runner/main.py` `_tick_schedules`, spec
§8.3): the names in the project manifest's `env_required` ∪ the row's
`job_payload.env_required` (D-P1-7) were checked against the project's
**canonical** `.env` — the file `provision_env_files` copies from, i.e.
`resolve_delivery_cwd(..., is_deploy=False) / <delivery.env_files or .env>`;
for atlas (dev-repo topology) that is `~/Documents/repos/atlas/.env`, NOT
`projects/atlas/.env` — and at least one declared name was absent. The row
ran no session (nothing to burn); `last_run_at`/`next_run_at` advanced so it
re-checks at its next slot; one `schedule_deferred` record per deferral and
one DM per project per UTC day. Names only: the pre-check never reads a
value. `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN`
and any `ANTHROPIC_*` can never cause a deferral (INV-3 — atlas's manifest
declares `ANTHROPIC_API_KEY` and its `.env` correctly lacks it).

Known today (2026-10-21): the four `atlas-swing-supervise-*` /
`atlas-swing-trade-*` rows declare `TRADIER_SANDBOX_TOKEN`
(`scripts/seed-schedules.sh`) and the atlas `.env` does not have it — they
defer by design until the owner provisions the token (re-cut plan §7).
**pickem**: its manifest declares two names that are present today, so its
rows run; if a future `.env` change drops one, pickem rows start deferring —
intended, and the DM names the file and the key.

### Fix

Provision the key (add `KEY=...` to the named `.env`; the next slot runs —
nothing to restart, no row to touch), or remove the name from the manifest's
`env_required` (an atlas-repo change, never an INV-4 server patch) /
`job_payload.env_required` (`scripts/seed-schedules.sh` + re-seed). A
deferral is not a failure: no `jobs` row exists, nothing to retry.

### Prevention

Declare only names the skill actually needs; `.env` edits on the canonical
checkout are the owner's — `scripts/backup.sh` seals that file nightly.
Fail-open rules (`tests/test_provisioning_gap.py`): no project, no/invalid
manifest, an unreadable `.env` or an empty list never defer a row — the ONLY
trigger is a positively declared name that the file positively lacks.

## Symptom: a job that visibly did its work ends `failed` with `terminal_reason=error` and a SQL error in `error_message` (e.g. `value too long for type character varying(N)`) — 2026-10-28

**Seen**: Codex-lane job `0e09233d` (2026-10-28): the executor ran, `turn_completed` carried 38,799 input tokens, the pre-push gate skipped on an empty diff, then `job_failed` with `StringDataRightTruncationError … character varying(24)` on the `UPDATE jobs SET cli_version=…` stamp. The row had no tokens and a failure DM went out.

**Cause**: the post-session column stamp (`session.run_session`, the one-site UPDATE of the 008 columns) raised, and until 2026-10-28 that exception failed the job. The value was `codex --version`'s first line, `codex-cli 0.162.0-alpha.17.2`, 28 chars into a 24-char column.

**Fix (in tree since 2026-10-28)**: `result_capture.cli_version_column` normalises the value for both lanes; the stamp is guarded — a failure is audited as `result_stamp_failed{error}` and the job completes, with `main._finish_job` re-stamping tokens/cost from the result dict.

**If you see it again**: `grep result_stamp_failed volumes/audit_log/<job>.jsonl` — the `error` names the column; compare the value the lane produced (`executor_started.cli_version` for Codex, `session.cli_version()` for Anthropic) with the ORM width in `src/models.py`. A job with a `result_stamp_failed` row but a `completed` status is the guard working; the tokens on the row come from the terminal transition. After a guarded failure three columns stay NULL on the row — `cli_version`, `duration_api_ms`, `sdk_cost_usd` — because `main._terminal_values` does not carry them; tokens, `num_turns`, `cost_usd_list`, `terminal_reason` and `model_served` are re-stamped.

## Symptom: runner log says `job no longer queued at claim time — not run (cancelled or claimed elsewhere)` — 2026-11-17

**Cause**: INV-9 claim guard. The runner popped a job id from Redis, read the row as `queued`, but by the time it claimed the row with its guarded `UPDATE … WHERE status='queued'` someone else had changed it — almost always a user cancel (`/cancel`, the task button, `/clear`, `DELETE /api/jobs`) that raced the pop, occasionally a second worker. The job did not run, nothing was written for it, the slot was released.

**Action**: none. The row shows the state the other writer gave it (`cancelled` with `terminal_reason=interrupted`, or `running` under another worker). A burst of these lines with no cancels behind them would mean duplicate ids in `jobs:queue` — check `redis-cli lrange jobs:queue 0 -1` for repeats and `reconcile.requeue_stranded_queued` in the runner log.

## Symptom: a skill's every run ends `completed` with `terminal_reason=max_turns`, nothing it built survives, and the same job is dispatched again the next day — 2026-12-02

**Cause**: the skill's `max_turns` is below what its procedure needs, and the agent cannot see its own turn count — so any "reserve N turns for close-out" instruction in the SKILL.md is unenforceable and a time-based seal (e.g. "close out at 70 min") never fires because the turn cap binds first. `max_turns` exhaustion is recorded as *completed* (INV-16) and deletes the workspace, so a workspace-isolated skill that has not pushed loses everything, including any state counter it incremented inside the clone. Seen on `mm-engineer`: 7/7 runs died at `max_turns: 100` after 100–116 tool calls and 23–44 minutes, zero commits, and the `cycle.json` attempt counter never reached `origin/main`, so the loop's 2-attempt cap never tripped and `mm-resume` re-dispatched the identical stage daily (~$13 a run).

**Diagnostic**:
```bash
# which kinds never finish, and how many tool calls they make before dying
psql assistant -tA -F' | ' -c "select kind, count(*) filter (where terminal_reason='ok') ok, count(*) filter (where terminal_reason='max_turns') mt, round(avg(num_turns) filter (where terminal_reason='ok')) ok_turns from jobs where completed_at > now()-interval '60 days' group by kind having count(*) filter (where terminal_reason='max_turns') > 0 order by mt desc"
# for one job: tool-call count, wall minutes, did it ever commit/push, last words
f="$HOME/Library/Application Support/ai-server/volumes/audit_log/<job_id>.jsonl"
python3 -c "import json,sys; r=[json.loads(l) for l in open(sys.argv[1])]; tu=[x for x in r if x['kind']=='tool_use']; b=[x['input'].get('command','') for x in tu if x['tool_name']=='Bash']; print(len(tu),'tools; push' if any('git push' in c for c in b) else 'no push'); print([x['text'][:120] for x in r if x['kind']=='text'][-1])" "$f"
```

**Fix**: raise `max_turns` so the time ceiling binds first (sibling stages' `num_turns` on ok runs tell you the scale; the runner imposes no cap), and make the skill push a checkpoint after each phase that must survive — above all any counter the loop's caps depend on. Compare against the skill's own `session_timeout_seconds` so 200 turns cannot outrun the timeout at the observed pace.

**Prevention**: `tests/test_mm_skills.py::test_engineer_turn_budget_fits_its_procedure` pins the engineer's cap; the `schedule-monitor` / healthcheck do not see this (a `max_turns` row is `completed`), so review the first query above whenever a kind's cost rises without output.

**The partial variant (same day, two more kinds)**: a cap that sits *inside* the procedure's natural band produces a coin flip, not a 0% rate — `atlas-firm-rollup` 11 capped / 5 ok between 10-26 and 12-01 (`max_turns: 25`; ok runs 24–36 turns), `mm-report` 2 capped / 2 ok (`max_turns: 40`; ok runs 49 turns). A capped row's `num_turns` is exactly `max_turns + 1`, which is the quickest way to recognise one. The two root causes were different and both were procedural, so raising the cap alone would have been a symptom fix: the firm supervisor spent 8–14 turns per run re-discovering `DATABASE_URL` (not exported into the shell) and guessing `firm.checks` columns that do not exist — fixed by a deterministic, read-only `firm.cli status` block (atlas repo) that the skill reads in one call; the reporter wrote its memo and seventeen ledger entries, then died editing the CHANGELOG before its single end-of-run commit — fixed by splitting into a memo commit pushed first and a housekeeping commit after, plus reading spend from `jobs.cost_usd_list` instead of re-pricing audit logs (a third of its turns). Pins: `tests/test_atlas_skills.py`, `tests/test_mm_skills.py::test_report_*`. Audit logs older than ~2 weeks are pruned, so run the diagnostic while the evidence exists.

**The vertical-wide variant (2026-12-04)**: the first query above, run two days later, showed six more kinds — `atlas-advisors-ingest` 6/6 capped at 60, `atlas-quant-validate` 3/3 at 60, `atlas-value-research` 3/3 at 80, `atlas-quant-governor` 2/3 at 40, `alpha-governor` 9/69 at 50, `atlas-build` 2/5 at 90. Every trace had the deliverable WRITTEN (claims, reports, audit entry, sealed card) and a single commit planned for the end; two had even committed and died inside `git pull --rebase` before the push. The turns went to four recurring wastes: hand-rolled heredocs for steps a CLI should own (fixed in atlas by `advisors.ingest_cli` + an `extractions.jsonl` resume log), re-reading inputs because output was batched for the end (fixed by per-item `commit-claims` and per-persona pushes), schema and tooling discovery (`\d schedules`, hunting for a ruff binary that is not a gate — fixed by naming the columns and the gates in the skill), and side quests before the push (a code fix after the sweep, forensics on the runner after a liveness query — fixed by "artifacts pushed first, everything else second"). Rule of thumb that fell out: **the push is the deliverable; commit, rebase and push are one Bash call; housekeeping is a second commit.** Pins: `tests/test_atlas_skills.py` (cap floors, ordering, byte-identical staging copies — the quant-validate GOTCHAS had silently forked for two months).

**Related trap while dispatching the fix**: `psql -tA -c "INSERT … RETURNING id"` prints the command tag (`INSERT 0 1`) after the id; captured into a variable and pushed to `jobs:queue` it becomes `malformed job_id in queue` in `runner.out.log` and the row sits `queued` forever (four instances since 08-17, latest 12-04). Pipe through `head -1` as `scripts/healthcheck-all.sh` does.

## Symptom: a server deploy is recorded `failed` with "exit code 143" although the new code is live, and a second `server-deploy` job runs right after it — 2026-12-03

### Cause
The deploy session restarts the runner it is running in. Until 2026-12-04 the skill scheduled that restart with a fixed `sleep 20`; a session that kept working after scheduling it (on 12-03: writing a note about a wrong file name in its own stash command) was killed by the restart. `_finish_job` recorded exit 143 as `failed`, a failed-job card went to Telegram, and the escalation chain re-ran the deploy, which found nothing left to do.

### How to tell it apart from a real failure
- `git -C "$SRV" rev-parse HEAD` equals `origin/main`, and the web, bot and runner processes all started AFTER the pull (`ps -o lstart= -p <pid>`).
- The failed job's audit log ends with the gate green and the restart scheduled; the error is only `Command failed with exit code 143`.
- The follow-up job (created_by `escalation:<id>`) completes in a couple of minutes without restarting anything.

### Fix
Nothing to redo: the deploy is in place. Since 2026-12-04 the restart is done by `scripts/restart-runner-after-deploy.sh`, which waits for the deploy job to leave `running`. If it recurs, read `volumes/logs/runner-restart.log`: "max wait reached" means the session was still working four minutes after step 4.

### Prevention
In `skills/server-deploy/SKILL.md` the restart command is the session's last command; everything else is written before it.

## Symptom: a request on the Project Desk says "working" but no job is running — 2026-12-04

### Cause
One of the holds on new work is in force, a job was killed by a runner restart, or the request has gone to the owner.

### Diagnosis
- The request's check note on the Desk says which: "order N of M waiting to start (…)" names the hold — the Claude window is paused, the desk has started its daily number of worker jobs (`DESK_WORKER_JOBS_PER_DAY`), or the request passed its spend limit and an open "This request has cost $X …" card is under Needs you.
- `SELECT title, status, round, evidence->>'held', evidence->>'failed_reason' FROM desk_work_orders WHERE item_id='<request id>' ORDER BY created_at;`
- A worker or evaluator job that died in a deploy's runner restart (`terminal_reason=interrupted` or "exit code 143") is started again once by the next tick; a second such death fails the order and wakes the manager.

### Fix
Nothing by hand in the normal case: answer the card under Needs you, or wait for the pause to lift. To stop everything a request is doing, cancel the request on its card — its orders and their live jobs go with it. To stop all building while leaving the boards and chat working, set `DESK_ORDERS_ENABLED=0` in the server's `.env` and restart the runner.

### Prevention
Do not push to `origin/main` (a deploy restarts the runner) while a Desk worker is mid-build unless the work can afford one retry.

## Symptom: `atlas-trader-research` hits `session_timeout` mid close-out (ledger/GOTCHAS/CHANGELOG written, commit+push NEVER happened)

### Diagnostic
```bash
# Terminal event is session_timeout and tail of audit shows Edit ops to CHANGELOG/GOTCHAS/LEDGER:
tail -40 volumes/audit_log/<job>.jsonl | grep -oE '"tool_name": "[^"]+"|session_timeout|terminal_reason'
ls "volumes/workspaces/<prefix>-atlas" && git -C "volumes/workspaces/<prefix>-atlas" status --short
```
Signal: the workspace still exists with `M trader/evaluation/LEDGER.md`, `M CHANGELOG.md`, `M integrations/ai-server/skills/atlas-trader-research/GOTCHAS.md`, and untracked `trader/research/T-####/` + `trader/tests/research/test_t####*.py` — writes landed, the final `git commit && git push` did not.

### Root cause (diagnosed 2026-12-09, job `d9bd0a79`)
`session_timeout_seconds: 3600` is tight for a cycle with a compounded verdict (adversarial `VOID` **and** code-review `CHANGES REQUESTED`): the stage reconciliation + documentarian close-out together consumed ~15 min on top of a 45-min research run. Recent completed runs cluster at 33–57 min; this one hit 60:05. The skill's own 45-min escape hatch is sized for one unhappy-path verdict, not two. Everything the agent WROTE was correct and valuable — only the commit was lost.

### Fix (not auto-applied — workspace salvage is a human call)
Workspaces are preserved after terminal failures (per the volumes guard). Salvage path, ONLY if the owner confirms the content is wanted:
```bash
cd "/Users/alfredbot.ai.butler/Library/Application Support/ai-server/volumes/workspaces/d9bd0a79-atlas"
git -C . log --oneline -1                        # confirm base sha still matches dev repo HEAD
git -C . diff --stat                              # eyeball the four modified files
# Then in the DEV repo (single-writer topology forbids commits in the workspace clone):
cd ~/Documents/repos/atlas && git fetch origin && git merge --ff-only origin/master
# Copy the four modified files over, review, commit + push from the dev repo.
```
Do NOT just `git commit` inside the workspace clone and let the next job's sync do the push — that is the pattern the atlas dev-repo CLAUDE.md incident 2026-07-09 explicitly forbids (runtime commits block all future ff-only deploys).

### Prevention (durable path)
- If 1-in-10 close-out-timeouts is tolerable, do nothing — the weekly cadence self-heals.
- If not: either tighten the skill's escape-hatch clock from `45 min` to `40 min` (skill text change, very-low risk), or bump `scripts/seed-schedules.sh` payload for `atlas-trader-research` from `session_timeout_seconds:3600` to `4500` (still under the `SESSION_TIMEOUT_CAP_SECONDS=5400` ceiling in `src/runner/session.py`). Either is a skill/infra patch, not a server-code change. Do **not** keep bumping the timeout above the cap; the real durable answer, if this becomes chronic, is the per-stage child-job split already prescribed for `atlas-momo-research` above.
