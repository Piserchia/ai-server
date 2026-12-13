## 2026-12-13 — GOTCHAS: 4 runtime learnings from scout job 6c239b13

**Files created**: none
**Files changed**: `skills/alpha-scout/GOTCHAS.md` — four entries inserted
  immediately before the F-08 NAV-source scope entry (same precedent as the
  2026-10-19 / 2026-10-22 / 2026-11-19 / 2026-11-21 entries):
  (1) **sibling-ledger offer check is now 2/2/0/0, both pairs false positives**
  — refines check (4) of the 2026-10-22 "mining sources are ALL provably
  exhausted" entry. Momentum's two hits are a code defect in
  `alpha-lab/alphalab/governance.py:14` (momentum's `ENTRY_RE` is `$`-anchored,
  causing silent ledger entry loss); trader's two are quota/outage accounting
  that merely counts `alpha-scout` jobs. The CONCLUSION stands — zero mined
  candidates — but a future run must `Grep -C 6` and confirm a hit is an
  explicit offer before spending a slot on it.
  (2) **fence/mining state UNCHANGED since the 2026-11-21 run** — both re-sweep
  triggers still unfired, so the 2026-10-22 saturation map needs no re-walk.
  FAMILIES.md byte-unchanged since 2026-09-23 (~81 d, zero `status: proposed`),
  newest DECISION still [E-0191] (2026-10-22), ~163 governor PROTOCOL-VIOLATION
  entries since carrying no offered-but-unfiled item. Capacity 25/23/2 vs
  `max_active_ideas: 4`, INBOX unchecked = 0. Report "2 slots free, fence-bound",
  never "at capacity".
  (3) **parked holds are now the longest-standing items in the lab** —
  [E-0087] A-0011 72.8 d, [E-0118] A-0014 67.5 d, governor logged its
  32nd/31st consecutive hold in [E-0354]; governor's own "effective working
  width 0" and "52.0 d with zero `alpha-research` completed" readings now
  match the scout's escalation. Two further owner items ride along:
  [E-0184] three TRIAGE rows failing `alphalab.cli audit` (52.2 d, 34+
  identical re-files), and [E-0354] section 2's root cause (governor duty 1
  sequences its double-dispatch guard but never names the HOLD check, so two
  cold seats mis-dispatched A-0011 within 17 h — blast radius nil). Keep
  escalating all four by id every run.
  (4) **do NOT add a third prose family proposal** — [E-0272] section 1 holds
  `F-09 treasury-auction-supply-concession — status: proposed` written
  verbatim-in-substance, explicitly distinct from [E-0193] section 5d's F-09
  `accounting-quality / issuance` (EDGAR XBRL) which was power-dead at N = 0.
  One power-alive, copy-paste-ready family sitting unflipped 23 d; flipping it
  is the single cheapest owner write that restores non-zero working width.
**Why**: the alpha-scout session (job 6c239b13-b716-4cfd-bcdf-88db46d69527,
  2026-12-13 AM schedule) measured these findings under the read-only guard
  profile (INV-20) and cannot write them itself — the scout's Edit was
  guard-denied as the 2026-10-22 "scout cannot write its own GOTCHAS" entry
  predicted; this server-patch is the sanctioned route (same precedent as
  the 2026-10-19 / 2026-10-22 / 2026-11-19 / 2026-11-21 CHANGELOG entries).
  Payload explicitly forbids code changes.
**Side effects**: None — documentation-only change. No code, no other skill,
  no atlas file, no FAMILIES.md, no LESSONS.md, no budget.yaml touched. The
  notify/scheduler gate at `src/notify/outbox.py:113` is unchanged; the four
  owner-items highlighted by entry (3) (A-0011, A-0014, [E-0184], [E-0354]
  section 2) remain owner-decisions and are not addressed here.
**Gotchas discovered**: entry (1) is the second time check (4) of the
  2026-10-22 "mining sources are ALL provably exhausted" instruction needed
  sharpening with run-measured data — both times the conclusion survived but
  the instruction's wording ("Grep returns no matches") was too brittle. The
  false-positive mechanisms (a repo bug in a sibling vertical, quota/outage
  accounting) are the kind of drift the two-line grep cannot see without `-C`
  context.

## 2026-11-21 — GOTCHAS: 4 runtime learnings from scout job 109652b9

**Files created**: none
**Files changed**: `skills/alpha-scout/GOTCHAS.md` — four entries inserted
  before the F-08 NAV-source scope entry (same precedent as the 2026-10-19 /
  2026-10-22 / 2026-11-19 entries):
  (1) **the dark channel is BOTH routes, not just the summary** —
  `TASK_QUESTION:` is also dark for a schedule-fired scout, completing the
  2026-11-19 "SKILL.md step 6 is a NO-OP" entry. Traced at source:
  `should_notify_job` (`src/notify/outbox.py:93-114`) excludes
  `origin_channel="scheduler"`; `_update_task_after_job` (`main.py:1666`) is
  the only consumer of `task_question` events and `_process_job` calls it
  only under `if job.task_id:` (`main.py:746`) while `_tick_schedules` builds
  scheduled jobs with no `task_id`; a dispatched child inherits `"scheduler"`
  via `effective_origin_channel` (`main.py:1389`) so it cannot launder the
  message either; the only live route is `status == "failed"` and that must
  NOT be exploited. This is the mechanism behind the governor's standing
  "[E-0278] §1" complaint and a plausible cause of [E-0087]/[E-0118] sitting
  51/46 days unanswered.
  (2) **Grep's `glob=` DOES accept `**/` even though it rejects `*/`** —
  sharpens the 2026-10-05 entry: `Grep(pattern='"stage"', path="<atlas>/
  alpha-lab/ideas", glob="**/state.json")` returns all 25 lines in one call;
  the capacity check is now one Glob + one Grep with no per-idea Read
  fan-out.
  (3) **capacity is NOT the binding constraint** — measured 2 non-terminal
  ideas against max_active_ideas=4 and 0 unchecked INBOX lines, yet the run
  files nothing because the fence is saturated and mining is dry (no
  DECISION since [E-0191]; ~50 entries since are all PROTOCOL-VIOLATION
  self-reports). Report "2 slots free, fence-bound" not "at capacity" —
  the two readings imply opposite owner actions.
  (4) **two prose family proposals already stand unflipped** — [E-0193] §5d
  (EDGAR) and [E-0272] §1 (treasury-auction); FAMILIES.md is byte-unchanged
  since 2026-09-23 with zero `status: proposed` sections. SKILL.md step 6's
  invitation to propose a third is padding when two sit unactioned.
**Why**: the alpha-scout session (job 109652b9-a239-424e-a0fb-97b94e6ede67,
  2026-11-21 pm schedule) measured these findings under the read-only guard
  profile (INV-20) and cannot write them itself — the scout's Edit was
  guard-denied as the 2026-10-22 "scout cannot write its own GOTCHAS" entry
  predicted; this server-patch is the sanctioned route (same precedent as
  the 2026-10-19 CHANGELOG entry). Payload explicitly forbids code changes
  and names owner item #20 (widening `COMPLETION_DM_CHANNELS` is an owner
  decision, read as intentional Phase-1 spec per [E-0278] §1) as the
  boundary this docs-only patch respects.
**Side effects**: None — documentation-only change. The notify/scheduler
  gate at `src/notify/outbox.py:113` is unchanged; a separate server-patch
  (contingent on owner approval of item #20) is required to actually
  deliver scheduled-scout escalations.
**Gotchas discovered**: the 2026-11-19 entry framed the gap as "summary
  never reaches Telegram" — that framing was incomplete, because
  `TASK_QUESTION:` has the same silence by a different mechanism
  (missing task_id, not missing channel). Both routes fail-shut for the
  same class of jobs (scheduler-created, no task_id), and both would need
  a code change to open.

## 2026-11-19 — GOTCHAS: fence still saturated + scheduled-run Telegram-summary delivery gap

**Files created**: none
**Files changed**: `skills/alpha-scout/GOTCHAS.md` — two entries inserted
  before the F-08 NAV-source scope entry: (1) the 2026-10-22 "fence
  substantively saturated" picture is STILL CURRENT per the three scout
  runs that followed (2026-10-20 AM 9696ab18, 2026-10-20 PM f7c1e8f5,
  2026-10-21 AM 4579a8f5); A-0011 parked 49 days, A-0014 parked 44 days;
  future routine schedule-fired runs should cite the 2026-10-22 entry and
  skip straight to the parked-DECISION escalation line. (2) SKILL.md step 6
  ("Summarize (Telegram)") is factually a NO-OP for every schedule-fired
  scout run because `src/notify/outbox.py:113` gates completion DMs on
  `origin_channel in ("telegram","web","cli")` and scheduled jobs carry
  `origin_channel="scheduler"`, so `build_job_notice()` returns None and
  no notice is ever enqueued. This is intentional Phase-1 spec (outbox.py
  lines 61–66), but SKILL.md step 6 was written as though delivery
  happened — it does not, which is a plausible contributor to [E-0087]/
  [E-0118] sitting 49/44 days unanswered. On-demand `/task alpha-scout`
  from Telegram DOES deliver, hiding the asymmetry.
**Why**: The scout session cannot write its own GOTCHAS under INV-20 and
  cannot in any case diagnose the delivery gap from read-only + dispatch —
  the gap is in `src/notify/outbox.py`, outside the scout's read surface.
  Record the asymmetry so no future scout burns a slot assuming the
  summary reached the owner, and so the eventual code fix (adding
  `"scheduler"` to COMPLETION_DM_CHANNELS or special-casing alpha-scout
  in `build_job_notice`) has a documented pointer.
**Side effects**: None — documentation-only change. The spec gate at
  outbox.py:113 is unchanged; a separate server-patch is required to
  actually deliver scheduled-scout summaries.
**Gotchas discovered**: the Telegram-summary gap is itself a new class
  of "skill step X is a spec-level no-op" — any skill with a scheduled
  trigger and a step that assumes a completion-DM delivery is similarly
  silent today. Candidates to audit: anything with a schedule row and
  a Telegram-summary step.

## 2026-10-22 — GOTCHA: fence-saturation map + mining sources exhausted (from scout job 4b7c76c9)

**Files created**: none
**Files changed**: `skills/alpha-scout/GOTCHAS.md` — three entries inserted
  before the F-08 NAV-source scope entry: (1) THE FENCE IS NOW SUBSTANTIVELY
  SATURATED — per-family map (F-01..F-08) showing every free-data-reachable
  expression of seven of eight open families is lesson-terminated and the
  two remaining open routes are the two owner-parked ideas A-0014/A-0011;
  (2) all four mining sources are exhausted as of [E-0191] with cheap
  one-shot checks (INBOX unchecked = 0, [E-0109] HARVESTED by terminal F-06
  trio, every §2c slot DECLINED/DENIED with numbers, other verticals'
  ledgers hold zero alpha-lab offers); (3) the scout CANNOT write its own
  GOTCHAS — read-only guard profile INV-20 denies file mutation, so every
  entry reaches disk via a follow-up `server-patch`.
**Why**: the 2026-10-22 morning scout run swept the whole fence and filed
  nothing; the sweep established that seven of eight open families have no
  free-data-reachable expression a lesson does not prune and that the two
  routes lessons left open (F-03 small-cap, F-05 monthly) are the two
  owner-parked ideas A-0014/A-0011 — so the entries save every future run a
  ~30-minute re-derivation and, critically, mark the [E-0109]
  offered-but-unfiled observation as HARVESTED (the trap that previously
  cost four `alpha-research` jobs). The alpha-scout session (job
  4b7c76c9-d7ab-42a8-a051-bcbe0b924e9f) measured these findings under the
  read-only guard profile and cannot write them itself; this server-patch is
  the sanctioned route.
**Side effects**: None — documentation-only change.

## 2026-10-19 — GOTCHA: 3 inbox-count learnings (recipe correction from job 98081219)

**Files created**: none
**Files changed**: `skills/alpha-scout/GOTCHAS.md` — three entries inserted before
  the F-08 NAV-source scope entry: (1) inbox count is INBOX.md unchecked lines,
  not `stage=="inbox"` (corrects the 2026-10-17 recipe; measured 5 stacked F-04
  dispatches, job ids 0236ae66/bf1fd342/9e5ad071/c04795c2/9d52f12e); (2) when the
  INBOX queue is non-empty a freed slot belongs to drain not generation — dispatch
  FIFO citing the INBOX line as binding pre-registration text; (3) the capacity
  ceiling is OWNER-PARKED SLOTS (A-0011/A-0014, 18/13 days), not over-production —
  escalate DECISION-REQUESTs by id in every Telegram summary until they clear.
**Why**: the alpha-scout session (job 98081219) measured these findings under the
  read-only guard profile and cannot write them itself; this server-patch is the
  sanctioned route.
**Side effects**: None — documentation-only change.

## 2026-10-18 — GOTCHA: correct stale "virgin open families" entry

**Files created**: none
**Files changed**: `skills/alpha-scout/GOTCHAS.md` — one entry appended
**Why**: The 2026-10-05 entry listed F-04/F-06/F-07 as the three virgin
  families with "no lesson check beyond the family's own stated caveat."
  Since then, F-06 was entered (A-0016/A-0017/A-0018, all NO-GO) and
  F-07 was entered (A-0019 NO-GO, A-0020 in triage). LESSONS.md now
  records critical constraints for both: F-06's RSI-2 differentiation
  rule was tightened from Jaccard-overlap to PAYOFF-at-card-stage, its
  "exclude disclosure days" escape hatch is closed, and F-07's nine-sleeve
  monthly expression is dead on power (wider cross-section required).
  Only F-04 remains virgin. The stale entry now steers future scouts
  toward F-06/F-07 as lesson-free ground when they are not; the new entry
  supersedes it with current facts and the binding lesson constraints.
**Side effects**: None — documentation-only change.

## 2026-10-17 — GOTCHA: free capacity slot ≠ license to generate when INBOX non-empty

**Files created**: none
**Files changed**: `skills/alpha-scout/GOTCHAS.md` — one entry added
**Why**: 5 consecutive F-04 scout runs each filed a new idea while prior
  INBOX cards sat unreviewed, wasting job slots. The gotcha documents the
  rule: count `inbox` stage ideas alongside non-terminal active ideas before
  deciding to generate; treat `inbox_count + active_non_terminal >=
  max_active_ideas` as "pipeline full — do not file."
**Side effects**: None — documentation-only change.

## 2026-10-09 — Preload `.context/SYSTEM.md` via context_files

**Files created**: none
**Files changed**: `skills/alpha-scout/SKILL.md` (frontmatter `context_files`)
**Why**: review-and-improve Rec 2 context-files audit (proposal
138421f5-e363-42b0-bb9a-ae0fbe2dbb76, src/runner/retrospective.py:
context_consumption) found alpha-scout Read `.context/SYSTEM.md` on 31 of
32 runs (97%) over the last 30 days without the file being in the skill's
`context_files` frontmatter. Adding it makes the Read deterministic
(every run, driven by the directive's "Read these files first" list the
runner builds at `src/runner/session.py:174-177`) instead of ad-hoc. The
Read tool call is NOT eliminated — `context_files` is a reading LIST, not
a content preload — so the proposal's "~32 Reads/month saved" framing is
wrong (flagged in-session by the code-review subagent for the
review-and-improve retrospective analyzer to correct upstream).
Frontmatter-only change; no markdown-body edits, so the system prompt
body and skill behavior are unchanged.
**Side effects**: None — body unchanged; directive gains one bullet
pointing at a file the agent was already reading 97% of the time.
**Gotchas discovered**: review-and-improve Rec 2 analyzer treats
`context_files` as a content preload. It is not — it is a reading list
appended to the directive. Proposals framed as "eliminate N Reads/month"
via `context_files` should be re-framed as "make the Read deterministic";
if content-preload is genuinely desired, that is a different change
(runner would have to read + inject file contents into the system
prompt).

## 2026-10-05 — GOTCHAS: 3 runtime learnings from evening scout run (job c515b971)

**Agent task**: docs append — record three GOTCHAS entries the read-only
  evening scout session (job c515b971) could not write itself (INV-20)
**Files changed**:
- `skills/alpha-scout/GOTCHAS.md` — three entries inserted before the
  F-08 scope entry: (1) Grep's `glob=` filter has the SAME single-`*`
  directory-wildcard blind spot as Glob's pattern — `glob="*/state.json"`
  returns zero matches even when 14 files match; use absolute `**` Glob
  + per-file Reads; (2) F-04/F-06/F-07 are virgin families never filed
  into — generative ground when mining existing families runs dry (with
  F-06's discharge criteria referenced); (3) F-08 NAV source working
  endpoints proved by A-0013 cycle-1 (keyless SSGA 6c-11 navhist/pdhist
  xlsx URLs confirmed).

**Why**: The Grep `glob=` false-zero is a third variant of the false-zero
capacity-check failure class the file already documents twice; all three
must be on record so future runs choose the absolute-`**`-Glob + Reads
pattern consistently. The virgin-families entry prevents needless lesson
sweeps when F-01/F-05/F-08 run dry. The F-08 NAV endpoint entry avoids
future runs inventing an unverified source when a proved one is on record.
**Side effects**: None — documentation-only change.

## 2026-10-04 — GOTCHAS: corrected Glob remedy + 4 new runtime learnings

**Agent task**: correct the 'capacity-check Glob false-zero' gotcha (the
  `path=` remedy recorded earlier this day DOES NOT WORK) and add four new
  scout gotchas from the evening run (job 3cfb6098)
**Files changed**:
- `skills/alpha-scout/GOTCHAS.md` — inserted 5 bullets before the F-08
  entry: (1) corrected Glob mechanism — `path=` is ignored, single-`*`
  across a directory level silently matches nothing, `**` in an absolute
  pattern is required; (2) Bash sandbox covers atlas path, use
  Glob+Read+Grep instead; (3) sealed-but-unrun blind spot — `carded`
  ideas absent from trial registries must be caught by a second Grep pass
  before filing; (4) all current refinement slots are spent-or-declined;
  (5) mining the DECISION's uncovered-ground section beats inventing, with
  F-03 PEAD routing note (consensus-free EDGAR path only).

**Why**: The earlier `path=` remedy was measured in production and failed;
leaving it unqualified would cause future runs to continue hitting the
false-zero capacity bug and over-filing ideas.
**Side effects**: None — documentation-only change.

## 2026-10-04 — GOTCHAS: capacity-check Glob false-zero + F-08 NAV-source scope

**Agent task**: docs append — record two runtime-discovered gotchas
**Files changed**:
- `skills/alpha-scout/GOTCHAS.md` — two entries appended: (1) Glob
  false-zero when capacity check runs from ai-server workspace cwd instead
  of the atlas repo path; (2) F-08 candidates require an explicit free NAV
  source name or triage blocks them as BLOCKED-ON-DATA.

**Why**: Glob with a relative path returns false-zero in the ai-server
workspace context; F-08 candidates consistently fail triage without a
named free NAV source. Documenting both to prevent recurrence.
**Side effects**: None — documentation-only change.
