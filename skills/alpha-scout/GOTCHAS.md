# alpha-scout — gotchas

- 2026-09-23 (birth): the fence is two files — FAMILIES.md `status: open`
  sections and LESSONS.md prunes. Everything else in the repo is context
  for MINING, not license to generate. When both give you nothing, zero
  files is the correct output.
- 2026-09-23: mined E-0006-class offers must quote the offering ledger
  entry verbatim in the idea_text (the A-0003 filing precedent) so triage
  can verify the provenance without a hunt.
- 2026-10-04 capacity-check Glob false-zero: the skill runs inside an
  ai-server workspace clone whose cwd is NOT the atlas repo. A bare
  `Glob("alpha-lab/ideas/*/state.json")` resolves relative to the
  workspace dir, finds nothing, and returns a false-zero active count —
  making the scout think the pipeline is empty when it is not. Always
  supply the explicit path parameter:
  `Glob(pattern="alpha-lab/ideas/*/state.json",
        path="/Users/alfredbot.ai.butler/Documents/repos/atlas")`.
  False-zero causes the scout to file new ideas past the capacity ceiling.
- 2026-10-04 capacity-check Glob, the REAL mechanism (supersedes the
  remedy in the 'capacity-check Glob false-zero' entry above): the
  `path=` parameter is IGNORED in this harness, and so is a single-`*`
  directory wildcard. Measured this run:
  Glob(pattern="alpha-lab/ideas/*/state.json", path="<atlas>") -> 0
  hits; Glob(pattern="<atlas-abs>/alpha-lab/ideas/*/state.json") -> 0
  hits TOO (single `*` across a directory level silently matches
  nothing); Glob(pattern="<atlas-abs>/alpha-lab/ideas/**/*.json") ->
  all 13 ideas. So `path=` does NOT fix the false zero. Use an
  ABSOLUTE pattern with `**`:
  `Glob(pattern="/Users/alfredbot.ai.butler/Documents/repos/atlas/alpha-lab/ideas/**/*.json")`
  then Read each A-####/state.json. Cross-check: Read on an absolute
  atlas path works fine even when Glob reports nothing, so if Glob
  says the pipeline is empty, verify with a Read of a known file
  before believing it. A false zero makes the scout file past
  max_active_ideas.
- 2026-10-04 Bash is sandboxed to the ai-server dir, not atlas:
  `wc`/`head` on an atlas path are BLOCKED ('may only … from the
  allowed working directories'). This is why the skill's 'no shell'
  framing holds in practice — do the whole capacity/mining sweep with
  Glob+Read+Grep, which all reach atlas normally. Grep with an atlas
  `path=` DOES work (unlike Glob's `path=`), including `glob=`
  filters.
- 2026-10-04 the sealed-but-unrun blind spot (E-0098/E-0099): four
  consecutive scout runs re-filed the same F-08 NAV-discount candidate
  that had been idea A-0013 since the second of them, burning three of
  12 daily job slots. A `carded` idea has run nothing, so it is in NO
  trials registry (legitimately — a card evaluates nothing) and its
  INBOX line is already checked: both registries a dedup sweep
  naturally reads report it as 'never tried'. Mandatory extra dedup
  step before filing ANYTHING: list non-terminal ideas/*/state.json
  (stage != verdict), then Grep each one's card.md and
  research/triage.md for the candidate's family string and two
  mechanism keywords. A hit => do not file.
- 2026-10-04 refinement slots are currently ALL spent-or-declined:
  A-0006/A-0007/A-0008/A-0009/A-0010 each DECLINED refinement
  explicitly with numbers in their DECISION, and the F-05 (daily +
  quarterly VRP) and F-01 (both daily-bar month-turn) expression
  questions are CLOSED by lesson. Don't hunt for §2c candidates in
  these — read the DECISION's own 'refinement DECLINED' paragraph
  first and save the sweep.
- 2026-10-04 mining beats inventing, and the richest vein is a
  DECISION's 'What this verdict explicitly does NOT cover' section —
  E-0096 item 3 handed over small-cap PEAD ('where the documented
  drift actually lives') as explicitly uncovered ground inside an open
  family. Quote that item verbatim in idea_text (the A-0003/E-0006
  precedent) so triage can verify provenance without a hunt.
  Corollary: consensus-SUE PEAD is NOT free-data feasible — swing
  DR-0005's FINNHUB_TOKEN has been unprovisioned since 2026-08-30, so
  any consensus-surprise formulation is BLOCKED-ON-DATA and must not
  be filed; the consensus-FREE (EDGAR 8-K Item 2.02 abnormal-return)
  formulation is the only F-03 route that clears the free-data gate.
- 2026-10-05 Grep's `glob=` filter has the SAME directory-wildcard blind
  spot as Glob's pattern (companion to the two entries above):
  `Grep(pattern='"stage"', path="<atlas>/alpha-lab/ideas",
        glob="*/state.json")` returns **No matches found** even though all
  14 files contain the string. A single `*` crossing a directory level
  matches nothing in this harness, in Grep's `glob=` just as in Glob's
  pattern. (Grep's `path=` DOES work, unlike Glob's — that part of the
  2026-10-04 entry still holds.) So the capacity check cannot be done as
  one Grep: use the absolute `**` Glob to enumerate the A-#### dirs, then
  Read each `state.json` individually (14 parallel Reads is cheap). A
  silent zero here is the false-zero failure mode again, one layer down.
- 2026-10-05 three of the eight open families have NEVER had an idea
  filed: **F-04 cross-asset-lead-lag, F-06 liquidity-mean-reversion,
  F-07 momentum-decay-structure**. All 14 ideas to date sit in five
  families (F-01 x2, F-02 x1, F-03 x2, F-05 x4, F-08 x2, plus the two
  pre-family microstructure kills and A-0001). When mining comes up dry,
  the virgin families are generative ground that costs no lesson check
  beyond the family's own stated caveat — and F-06's caveat is concrete
  and discharge-able (differentiate from the RSI-2-class quant-desk
  rejects R-0003/R-0007/R-0011; R-0011 is `rsi2_meanrev` on SPY/QQQ/IWM,
  REJECT on worst-fold Sharpe -0.0919, at `quant/reports/R-0011/`).
- 2026-10-05 F-08 NAV-source, the working endpoints (supplements the
  scope entry below): A-0013 cycle-1 PROVED the keyless SSGA 6c-11 files
  fetch for SPY/XLF/FLRN —
  `https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-<ticker>.xlsx`
  and `.../pdhist-us-en-<ticker>.xlsx` (legal basis: Rule 6c-11(c)(1)).
  Cite these rather than inventing a NAV provider; the provenance is in
  `ideas/A-0013/research/probe_data.json`.
- 2026-10-17 free capacity ≠ license to generate when INBOX is non-empty:
  a slot opening up in the pipeline (active ideas < max_active_ideas) does
  NOT mean the scout should immediately generate and file a new idea. If the
  INBOX queue (ideas with stage `inbox`, awaiting triage) already holds one or
  more cards, the pipeline is effectively full from the triage team's
  perspective — filing another card just deepens the unreviewed backlog and
  wastes a job slot. Confirmed by 5 consecutive F-04 runs that each filed a
  new idea while prior INBOX cards sat unreviewed. Rule: count `stage ==
  "inbox"` separately and add it to the active non-terminal count before
  deciding to generate. If `inbox_count + active_non_terminal >=
  max_active_ideas`, treat the pipeline as full and exit without filing.
- 2026-10-19 the inbox count is UNCHECKED INBOX.md LINES, not `stage: "inbox"`
  (corrects the recipe in the 2026-10-17 "free capacity != license to generate"
  entry above; the RULE in that entry is right and was vindicated this run, only
  its measurement instruction was wrong). No idea has ever carried
  `stage == "inbox"` -- the stages seen on disk are submitted/triaged/carded/
  backtesting/verdict -- so `count(stage == "inbox")` returns 0 forever and the
  guard it was supposed to arm never fires. The real queue of
  offered-but-unfiled candidates is the unchecked checkboxes in
  `alpha-lab/evaluation/INBOX.md`: a scout that hits the capacity ceiling
  QUEUES its candidate as a `- [ ]` line with no A-#### id, no state.json, no
  card.md and no trials row -- so it is invisible to every dedup surface except
  that one grep, and invisible to a stage-based capacity count entirely. Measure
  it with
  `Grep(pattern="^- \\[ \\]", path="<atlas>/alpha-lab/evaluation/INBOX.md",
        output_mode="content")`
  and add that to the non-terminal state.json count BEFORE the generate branch.
  Measured 2026-10-19: 3 non-terminal ideas + **5 unchecked INBOX lines** = 8
  against `max_active_ideas: 4`. Those five lines are FIVE CONSECUTIVE FILE-mode
  scout dispatches (jobs 0236ae66, bf1fd342, 9e5ad071, c04795c2, 9d52f12e, all
  2026-10-17) that each queued at capacity and filed nothing -- and all five are
  family F-04, because F-04 is the last virgin family and five runs in a row
  independently reached for it. Read the queue before generating or you will
  write a sixth.
- 2026-10-19 when a slot frees up and the INBOX queue is non-empty, the
  slot belongs to the QUEUE, not to generation. Draining is not production: a
  queued `- [ ]` line is exactly the offered-but-unfiled E-0006 class that
  PROTOCOL section 2b lists as a scout source and that the skill body tells you
  to prefer over invention. So the 2026-10-17 "treat the pipeline as full and
  exit" rule means *generate* nothing -- it does NOT mean dispatch nothing,
  because a drain takes the backlog 5 -> 4 where a new file takes it 5 -> 6.
  Dispatch FIFO (oldest unchecked line), cite the INBOX line as the BINDING
  pre-registration text rather than re-quoting it lossily into the payload
  (`jobs.payload` is not append-only evidence -- the [E-0110] dark-job class),
  and carry the sibling lines' conditioners as mandatory scored comparators
  where a queue line itself recommends it: job 9e5ad071's line records that one
  GLD/GDX panel scored with both its own and job 0236ae66's conditioner would
  resolve TWO queue entries in ONE capacity slot. Never auto-drain two lines in
  a session -- the queue lines are mutually informative and must be sequenced,
  so a NO-GO on one is evidence about the next.
- 2026-10-19 the ceiling's cause has been OWNER-PARKED SLOTS, not scout
  over-production, for ~3 weeks, and saying so is the run's highest-value
  output. A-0011 (backtesting 1/6, undischarged DECISION-REQUEST [E-0087],
  2026-10-01) and A-0014 (backtesting 0/6, undischarged [E-0118], 2026-10-06)
  have occupied 2 of 4 slots for 18 and 13 days, so effective working width is
  2 and the generator queues behind decisions only the owner can make. All five
  queued lines flagged this as an "OWNER-VISIBLE FINDING" and it is still
  unanswered -- which means a scout summary that reports only
  candidates/filed/dropped is burying the one thing that would unblock the
  flywheel. Escalate the parked DECISION-REQUESTs by id in the Telegram
  summary, every run, until they clear.
- 2026-10-22 THE FENCE IS NOW SUBSTANTIVELY SATURATED while still formally
  `open` on all eight families, and this — not capacity — is the binding
  reason a run files nothing. Measured this run (25 ideas, 23 verdicts,
  lifetime trials N **107** after [E-0191]): every free-data-reachable
  expression of seven of the eight families is terminated by a lesson that
  also closes its escape hatch, and the two routes lessons left explicitly
  open are the two PARKED ideas themselves. Per family:
  · F-01 — both daily-bar month-turn expressions closed ([A-0005] SPY-only,
    [A-0010] cross-sectional); remainder is the month-end auction ([A-0002]
    ceiling). Tax-date and expiry sub-mechanisms are NOT lesson-pruned but
    die pre-filing on power (an annual event buys ~25 blocks ~= 8/fold vs the
    >=30-per-OOS-slice floor) and on data (OI-by-strike is not free; the
    OI-free version is mechanism-thin, [A-0001]).
  · F-02 — deletion branch dead ([A-0012]); remainder is the effective-date
    auction ([E-0113] verbatim). An addition-announcement anticipation idea
    is NOT pre-pruned but [A-0012](a) demands the flow's print session be
    observable and it is that auction — it would be the lab's SIXTH
    flow-calendar attempt against an explicit 0-for-5 common cause.
  · F-03 — large-cap consensus-free PEAD dead ([A-0006]); small-cap PEAD is
    **A-0014, parked**; consensus-SUE is BLOCKED-ON-DATA (FINNHUB_TOKEN
    unprovisioned since 2026-08-30). 'Horizons other than H=20' sits on
    A-0014's own panel = the E-0098/E-0099 sealed-but-unrun duplicate trap.
  · F-04 — FIVE pre-seal deaths (A-0021..A-0025), lifetime N still **0**;
    [A-0023](d) closed the same-session pair from both sides and
    [A-0024](1) closes the non-same-minute overnight-gap route
    arithmetically (needs >12-16 bps gross; the unconditional overnight pays
    0.0-6.4 bps/night). Do not file a sixth.
  · F-05 — daily expression closed ([A-0008]), quarterly closed ([A-0009]);
    the monthly horizon is **A-0011, parked**.
  · F-06 — three deaths; the 'exclude disclosure days' hatch is closed
    ([A-0018](a)) and any 'reversal after a decline' conditioner IS the
    traded leg's own return (corr ~0.9), which [A-0018](b) makes an
    ADVERSE-sign prior, not a neutral one.
  · F-07 — [A-0019]'s two prescribed repairs (wider cross-section, longer
    hold) were BOTH spent by [A-0020] and died; the measurement class is
    established as unable to resolve 15-30 bps/mo in either direction.
  · F-08 — all three free-data daily-bar expressions terminated
    ([A-0007]/[A-0013]/[A-0015], second recurrence [A-0016]); remainder is
    the primary market, not published free.
  Consequence for future runs: invention into this fence has now produced
  SEVEN consecutive NO-GOs (A-0019..A-0025), five of them dying pre-seal at
  triage for 0 cycles and 0 trials. The run's highest-value output is the
  prose family proposal plus the parked-decision escalation, NOT an eighth
  invented candidate. Re-do this sweep only if FAMILIES.md gains a
  `status: open` family or a DECISION lands a new offered-but-unfiled item.
- 2026-10-22 mining sources are ALL provably exhausted as of [E-0191], and
  each has a cheap one-shot check — run these four before any sweep:
  (1) INBOX.md unchecked lines = **0** (all 30 lines checked; the five
  stacked F-04 lines from 2026-10-17 were drained into A-0021..A-0025).
  (2) The [E-0109] offered-but-unfiled observation (A-0013's controls arm,
  +43.7 bps, t_nw 4.33, n=22) is **HARVESTED — consumed by the terminal F-06
  trio** (ledger line ~23709). It is the single most expensive trap in this
  skill's history: [E-0099]/[E-0113] record that the scout 'mines the same
  [E-0109] observation each run and nothing in its read path marks that
  observation as already harvested', which cost FOUR alpha-research jobs on
  two decided questions. It is now marked harvested HERE, which is the
  closest thing to the append-only 'mined' marker [E-0113] asked the owner
  for. Do not re-file it.
  (3) Every §2c refinement slot is DECLINED-OR-DENIED WITH NUMBERS, and the
  reasons are in the DECISION's own paragraph: A-0020 ([E-0191], re-checked
  by the validator today), A-0021 (0 cycles), A-0022 (DENIED — repair was
  already queued), A-0023 (DENIED — [A-0022](d): a margin on sample WIDTH is
  not standing), A-0024/A-0025 (DECLINED with numbers). Supersedes the
  2026-10-04 'refinement slots are spent-or-declined' entry with the current
  roster.
  (4) The other four verticals' ledgers (momentum|trader|swing|value) contain
  **zero** alpha-lab offers — Grep for `alpha-lab|scout` returns no matches
  in all four. This is a 4-call check; stop expecting a mined candidate from
  them until one of them writes an explicit offer.
- 2026-10-22 the scout CANNOT write its own GOTCHAS/CHANGELOG — the
  read-only guard profile (INV-20) PreToolUse-denies file mutation, so every
  learning entry in this file reached disk via a follow-up `server-patch`
  (see the CHANGELOG's own 2026-10-19 entry: 'the alpha-scout session ...
  cannot write them itself; this server-patch is the sanctioned route').
  Budget for this: put the full entry text in the Telegram summary so the
  owner can land it in one patch, and do not burn a retry on the denied
  Edit.
- 2026-11-19 the 2026-10-22 "fence substantively saturated" entry is STILL
  CURRENT, confirmed by the three scout runs that ran before this patch:
  2026-10-20 08:10 UTC (job 9696ab18) at 3 non-terminal + 3 queued = 6 vs
  max_active_ideas=4, 2026-10-20 20:10 UTC (f7c1e8f5) at 4/4 after the
  owner drained queued lines, 2026-10-21 08:10 UTC (4579a8f5) at 4/4 with
  the last queued F-04 INBOX line dispatched as a drain. All three invented
  zero candidates and re-reported the same per-family lesson-termination
  map. A-0011 has now been parked **49 days** (since 2026-10-01, [E-0087])
  and A-0014 **44 days** (since 2026-10-06, [E-0118]), so effective working
  width is still 2 — the same reading the 2026-10-22 entry recorded. Do not
  re-walk the per-family pruning map on a routine schedule-fired run: cite
  the 2026-10-22 entry and move the summary straight to the parked-DECISION
  escalation line. Re-do the full sweep only when FAMILIES.md gains a
  `status: open` family, a DECISION lands a new offered-but-unfiled item,
  or one of the parked slots frees.
- 2026-11-19 SKILL.md step 6 ("Summarize (Telegram)") is factually a NO-OP
  for every schedule-fired scout run — the summary never reaches Telegram.
  The gate is `src/notify/outbox.py:113` in `should_notify_job()`:
  `return task_id is None and (origin_channel or "") in COMPLETION_DM_CHANNELS`
  where `COMPLETION_DM_CHANNELS = ("telegram", "web", "cli")` at line 67.
  Scheduled jobs are enqueued with `origin_channel="scheduler"`, so on a
  completed scout job the function returns False, `build_job_notice()`
  returns None (line 156), and no notice is ever enqueued. This is
  INTENTIONAL spec — the comment at outbox.py lines 61–66 states 'every
  schedule row behaves as `notify=failures` in Phase 1' to suppress the
  10–20 machine-launcher DMs per day — but SKILL.md step 6 was written as
  though delivery happened. It does not. The summary survives only as
  `jobs.result['summary']` and the audit-log `final_message` event; a
  routine `/task alpha-scout` dispatched from Telegram DOES deliver
  (origin_channel="telegram" passes the gate), so on-demand runs look
  fine while twice-daily ones look dark — the asymmetry hides the
  failure. Consequence: every parked-DECISION escalation the scout
  has written into the scheduled summary has only ever landed on disk —
  which is a plausible contributor to [E-0087]/[E-0118] sitting 49/44
  days unanswered. Until a code change lands (candidates: add `"scheduler"`
  to COMPLETION_DM_CHANNELS, special-case `alpha-scout` in
  `build_job_notice`, or route the escalation through a non-suppressed
  channel such as a review-flagged task notice), treat the summary as a
  disk-only artifact and surface a parked-DECISION escalation via a
  route that does not go through the scheduled-completion gate.
- 2026-11-21 the dark channel is BOTH routes, not just the summary (completes
  the 2026-11-19 "SKILL.md step 6 is a NO-OP" entry): `TASK_QUESTION:` is dark
  for a schedule-fired scout too, so there is NO non-failure way for a
  scheduled run to reach the owner. Traced at source this run:
  (1) completion - `should_notify_job` (`src/notify/outbox.py:93-114`) returns
  False for `status="completed"` + `origin_channel="scheduler"` (not in
  `COMPLETION_DM_CHANNELS = ("telegram","web","cli")`, line 67).
  (2) question - `TASK_QUESTION:` writes a `task_question` audit event
  (`session.py:452`); its ONLY consumer is `_update_task_after_job`
  (`main.py:1666`), which `_process_job` calls exclusively under
  `if job.task_id:` (`main.py:746`). `_tick_schedules` builds its Job with
  `created_by="scheduler"`, `origin_channel="scheduler"` and **no `task_id`**
  (`main.py:2130-2140`), so the event is written and never read - no
  `awaiting_user`, no `_notify_task`, no DM.
  (3) no laundering via dispatch - `effective_origin_channel`
  (`main.py:1389`) makes a `system`-origin child INHERIT the parent's
  `"scheduler"`, so an `enqueue_job` child's completion DM is suppressed by
  the same gate.
  (4) the one live route is `status == "failed"` (`outbox.py:110-111`, always
  eligible). Do NOT exploit that by failing the job on purpose - a
  deliberately-failed scout run corrupts schedule-adherence telemetry and the
  terminal-reason vocabulary just to send a message.
  Consequence: this is the mechanism behind the governor's standing
  "[E-0278] section 1: it cannot tell the owner so through any channel but
  this file". Until a code change lands (add `"scheduler"` to
  `COMPLETION_DM_CHANNELS`, or special-case `alpha-scout`/`alpha-governor` in
  `build_job_notice`, or give scheduled alpha rows a task_id - all OWNER
  decisions, item #20), a scheduled scout's escalation is a disk-only artifact
  and the owner sees it only by reading `jobs.result['summary']` or the ledger.
- 2026-11-21 Grep's `glob=` DOES accept a `**/` prefix even though it rejects
  `*/` (sharpens the 2026-10-05 entry, which concluded the capacity check
  "cannot be done as one Grep"): measured this run,
  `Grep(pattern='"stage"', path="<atlas>/alpha-lab/ideas",
        glob="**/state.json", output_mode="content")`
  returned all **25** state.json stage lines in ONE call, where the same call
  with `glob="*/state.json"` returns "No matches found". So the whole capacity
  check is one Glob (`.../ideas/**/state.json`, for the roster) plus one Grep
  (`glob="**/state.json"`, for the stages) - no per-idea Read fan-out needed.
  The `*`-crosses-one-directory-level blind spot is real; `**` is the fix in
  Grep's `glob=` just as in Glob's `pattern=`.
- 2026-11-21 capacity is NO LONGER the binding constraint, and the summary must
  say which constraint actually binds: measured 25 ideas, 23 `verdict`, **2
  non-terminal** (A-0011 1/6, A-0014 0/6) against `max_active_ideas: 4`, and
  `^- \[ \]` in INBOX.md = **0** (28 of 28 checked). So 2 idea slots are FREE
  and the queue is EMPTY - the run still files nothing because the FENCE is
  saturated (2026-10-22 entry, still current) and MINING is dry: zero DECISIONs
  since [E-0191] 2026-10-22, every ledger entry since ([E-0192]..[E-0279], ~50
  entries) is a PROTOCOL-VIOLATION governor self-report carrying no
  offered-but-unfiled item, and lifetime refinements are exactly one (A-0008
  parent A-0004, depth 1). Do not let a free slot read as license (the
  2026-10-17 rule generalises): report "2 slots free, fence-bound" rather than
  "at capacity", because the two readings imply opposite owner actions.
- 2026-11-21 two prose family proposals ALREADY stand unflipped - [E-0193]
  section 5d (EDGAR) and [E-0272] section 1 (treasury-auction) - and
  FAMILIES.md is byte-unchanged since 2026-09-23 (`457e1fec`, ~60 d) with
  **zero** `status: proposed` sections. SKILL.md step 6 invites a prose family
  proposal; when two already sit unactioned, a third is padding. Cite the two
  standing proposals by ledger id and spend the summary on the parked holds
  instead.
- 2026-12-13 the sibling-ledger offer check is now 2/2/0/0, NOT 0/0/0/0, and both
  hits are FALSE POSITIVES (refines check (4) of the 2026-10-22 "mining sources
  are ALL provably exhausted" entry, whose instruction was "Grep for
  `alpha-lab|scout` returns no matches in all four"). Measured this run:
  momentum **2**, trader **2**, swing **0**, value **0**. Neither pair is an
  offer: momentum's two are a code defect (`alpha-lab/alphalab/governance.py:14`
  carries momentum's `ENTRY_RE` but `$`-anchored, converting mis-capture into
  silent ledger entry loss - a repo bug filed as a successor card, not a
  hypothesis), and trader's two are quota/outage accounting that merely counts
  `alpha-scout` jobs (14 starts before the 2026-10-12 seven-day pause; 9
  `auth_expired` failures in the 11-23 credential lapse). So the check's
  CONCLUSION stands - zero mined candidates from the four verticals - but a
  future run must not read a non-zero count as a new vein. Grep `-C 6` and
  confirm the match is an explicit offer before spending a slot on it.
- 2026-12-13 the fence/mining state is UNCHANGED since the 2026-11-21 run and the
  two re-sweep triggers are both still unfired, so the 2026-10-22 saturation map
  needs no re-walk: FAMILIES.md F-01..F-08 all `status: open` with **zero**
  `status: proposed` (byte-unchanged since 2026-09-23, now ~81 d), and the newest
  DECISION is still **[E-0191]** (2026-10-22) - every one of the ~163 ledger
  entries since ([E-0192]..[E-0354]) is a governor PROTOCOL-VIOLATION self-report
  carrying no offered-but-unfiled item. Capacity measured 25 ideas / 23 `verdict`
  / **2 non-terminal** vs `max_active_ideas: 4`, INBOX `^- \[ \]` = **0** (28 of
  28 checked), one lifetime refinement (A-0008, parent A-0004, depth 1). Report
  "2 slots free, fence-bound", never "at capacity" (2026-11-21 entry's rule).
- 2026-12-13 the parked holds are now the LONGEST-STANDING items in the lab and
  the governor has independently converged on the scout's own escalation:
  [E-0087] A-0011 **72.8 d** (`cycles_used` 1/6) and [E-0118] A-0014 **67.5 d**
  (0/6), both `stage: backtesting`, both parked behind an undischarged
  owner-only DECISION-REQUEST no stage job may discharge - the governor logged
  its **32nd/31st consecutive hold** on them in [E-0354]. With both occupied
  slots owner-parked and the other two unfillable (fence), the governor's
  "effective working width **0**" and "**52.0 d with zero `alpha-research`
  completed**" (newest completed row still `b26c4921`, A-0020, 2026-10-22) are
  the true state. Two further owner items ride along: [E-0184] three `TRIAGE`
  rows failing `alphalab.cli audit` (**52.2 d**, 34+ identical re-files), and
  [E-0354] section 2's root cause - governor duty 1 sequences its double-dispatch
  guard but never names the HOLD check, so two cold seats mis-dispatched A-0011
  within 17 h (`e4e4a7ac`, `d214ae25`, the latter retracted in-seat after 27 s,
  blast radius nil). Keep escalating all four by id every run.
- 2026-12-13 do NOT add a third prose family proposal (vindicates and sharpens
  the 2026-11-21 "two prose family proposals already stand unflipped" entry with
  the read text): [E-0272] section 1 holds **`F-09
  treasury-auction-supply-concession - status: proposed`**, written
  verbatim-in-substance into the ledger precisely so it would "survive the
  `result` blob it was born in" and make the owner's action "a copy-paste rather
  than a re-derivation" - dealers must bid at scheduled auctions and pre-hedge
  duration, the loser is the bidding obligation, and [E-0272] argues it escapes
  the 0-for-5 flow-calendar common cause ([A-0012](a), "the bar that holds the
  flow is not the bar the free panel prices") because supply is announced weeks
  ahead and absorbed over MULTIPLE DAYS, so a free daily panel can see it. It is
  explicitly distinct from [E-0193] section 5d's F-09 `accounting-quality /
  issuance` (EDGAR XBRL), which was **power-dead at N = 0**. That is one
  power-alive, copy-paste-ready family sitting unflipped **23 d** because INV-20
  makes the scout read-only and the self-sealing loop [E-0211] diagnosed means no
  writer it may dispatch can land it. Flipping it is the single cheapest owner
  write that restores non-zero working width.
- 2026-10-04 F-08 NAV-source scope: family F-08
  (etf-primary-market-frictions) requires that every candidate names the
  *exact free NAV source* in the idea_text, or triage blocks the card as
  BLOCKED-ON-DATA regardless of mechanism quality. Do not file an F-08
  candidate that mentions NAV without specifying the free source (e.g.,
  the issuer's public daily NAV CSV page, ETF.com download, or an Alpaca
  ETF spread proxy stated explicitly). The quality gate — mechanism +
  loser + free-data source — is satisfied only when the NAV provider is
  named, not implied.
- 2026-10-18 virgin-families update (supersedes the 2026-10-05 "three of
  the eight open families" entry): **F-04 cross-asset-lead-lag is now the
  ONLY remaining virgin family.** The other two have been entered and
  their first-round ideas have all reached verdicts:
  · F-06 (liquidity-mean-reversion) — entered 2026-10-07 by three ideas
    filed in one scout run: A-0016 (nav_discount_concession, NO-GO
    [E-0133/E-0134]), A-0017 (clv_reversal, NO-GO [E-0127]), A-0018
    (nonews_liquidity_reversal, NO-GO [E-0148]). The F-06 RSI-2
    caveat is now TIGHTENED by lesson [A-0018]: "differentiation from
    R-0003/R-0007/R-0011 must be measured in PAYOFF at card stage, not
    argued from a Jaccard overlap" — RSI-2 beat all three F-06 candidates
    in gross payoff. The "exclude scheduled-disclosure days" escape hatch
    is closed for the family (lesson [A-0018] §a). Future F-06 ideas
    must name a concrete mechanism by which a liquidity concession is
    paid and show at card stage that the proposed conditioner outperforms
    RSI-2 in gross payoff; a mechanism-difference argument alone is no
    longer sufficient.
  · F-07 (momentum-decay-structure) — entered 2026-10-17 by A-0019
    (momentum_decay_structure, intermediate-horizon "echo" momentum in
    nine sector-sleeve SPDR, NO-GO [E-0163]). Lesson [A-0019]: the
    family's premise survives (all signs were in the predicted direction)
    but the nine-sleeve monthly panel is dead on POWER before filing — a
    wider cross-section or longer hold is required. A-0020 (same family
    string, binding ruling [E-0159] item 1(i)) was in triage as of
    2026-10-18. Any new F-07 idea must prove its SE-against-DSR-bar
    arithmetic is satisfiable on a panel that is wider than nine names.
  · F-04 — no idea has ever been filed; the original caveat ("the other
    side is the slower venue's liquidity takers; sub-daily is
    lesson-pruned L-0002/L-0003") is still the only lesson gate.
  Pipeline as of 2026-10-18: 20 ideas (A-0001–A-0020) spanning seven
  FAMILIES.md families (F-01, F-02, F-03, F-05, F-06, F-07, F-08); only
  F-04 is virgin.
