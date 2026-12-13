# atlas-swing-evaluate GOTCHAS

- Dual-row DST crons: exactly one of -edt/-est lands in-window per day;
  the sibling's off_window run row is DESIGNED coverage, not a gap.
- Realized expectancy comes from swing.orders realized_pnl only — never
  from research YAMLs or backtest JSONs (poisoned-denominator rule).
- A stopless open stock lot = kernel breach = freeze recommendation now.
- 529-as-completed killed a governor before (08-17 incident): verify your
  own psql pulls returned rows before grading "no activity".
- `schedules.last_run_at` lies in TWO ways, not one. Known: it stamps at
  enqueue, so it understates lateness. New (G-0005): on scheduler recovery
  it can be stamped and `next_run_at` advanced with **no job row created
  at all** — observed 2/2 on the month-restricted DST crons
  (`atlas-swing-{supervise,trade}-edt`, `* 3-11 1-5`) vs 0/27 on
  unrestricted schedules. Both lanes then read "ran today" while dark for
  days. Grade liveness ONLY from `jobs.started_at` + terminal status.
- CORRECTION (G-0006): the stamp-with-no-job above is **not** scheduler
  recovery and **not** a DST/month-restricted-cron bug. It is the **D1
  provisioning pre-check** (`src/runner/main.py`, `if missing:` branch —
  sets `sched.last_run_at = now`, advances `next_run_at`, builds no Job on
  purpose). The discriminator is **`env_required` ∌ the project .env**, not
  the cron shape. Measured 2026-11-17: all 4 swing operational rows (the
  ones carrying `TRADIER_SANDBOX_TOKEN`) stamped with 0 job rows, while
  `atlas-swing-{evaluate,research}` stamped with 1 each. G-0005's 2/2-vs-0/27
  split was a coincidence of which rows carried the missing token. So DR-0012
  is misdiagnosed and **no scheduler/DST fix is owed** — don't chase it.
- D1 (2026-10-21) silently removed this governor's PRIMARY coverage source.
  Before it, every unprovisioned slot wrote a `swing.runs`
  `status='provisioning_gap'` row — the exact rows G-0001…G-0005 counted (77
  lifetime). After it a deferred slot writes **no `swing.runs` row at all**,
  so `swing.runs` reads identically (zero) for "deferred by design" and
  "worker dead" — precisely the 08-17 governor-dark ambiguity. The surviving
  evidence is OUTSIDE `swing.*`: `volumes/audit_log/schedules/<schedule_id>.jsonl`
  `schedule_deferred` events, plus one ops DM per project per UTC day
  (`notifications`). **Always pull the deferral stream before calling a zero-row
  window a dead lane** (G-0006: 37 events / 11 days proved 4 lanes healthy).
- Verify a DR's identity before citing it; the register has already drifted.
  The sandbox-token blocker is **DR-0001** (P0, filed G-0001). **DR-0005** is
  `FINNHUB_TOKEN`/PEAD, P2 — a different, lesser item. G-0004 and G-0005 both
  cited "DR-0005 (provisioning)" for the token, conflating two blockers under
  one number for two grades. `grep -o 'DR-00[0-9][0-9]' LEDGER.md | sort -u`
  for the highest number before filing a new one (swing's register, not the
  value/trader ones, which run ahead).
- Dirty-tree gate: distinguish **untracked** from **tracked-modified**. The
  cap-stop-orphan blocker (2026-11-01) was two *tracked* modifications whose
  mtimes matched a sibling's `max_turns` death minute. Long-lived untracked
  scaffolding (`AGENTS.md`, `.agents/`, `.codex/`, mtime 2026-09-30) is NOT
  that class: it blocks neither `git rebase` nor a path-scoped commit. Check
  `git status --porcelain` for a leading ` M`/`M ` before stopping, and stage
  by explicit path (never `git add -A`) so the untracked files stay out.
- Before blaming swing for a coverage gap, check whether the HOST died:
  `kern.boottime`, `last reboot`/`last shutdown` (a reboot with no paired
  shutdown record = unclean stop), and `pmset -g log` (no entries at all in
  the window = host gone, not asleep). G-0005 found a 100h16m dark window
  this way. Filter `pmset -g log` with `grep -v coreaudiod` — assertion
  spam buries the real events.
- An on-host watchdog CANNOT report its own host's death — it dies with it,
  and its last log line reads green. Do not accept "control exists" or an
  organic firing as closure for a liveness finding (G-0004 closed
  F6/DR-0007 that way; G-0005 had to reopen it). Closure needs an off-host
  deadman + an induced drill.
- `schedule-monitor`'s launchd plist has `RunAtLoad false`, so after any
  reboot the watchdog stays dark until the next 07:15 local slot. Always
  state that residual dark window when grading a post-recovery week.
- 2026-11-01 (G-0006 blocked): the dirty-tree gate is not hypothetical —
  **a sibling governor's cap-stop head-of-line blocks this one**, because
  all atlas governors share one dev clone. Signature: `atlas-trader-evaluate`
  ran 10:00–10:12 EST, wrote its finished 511-line `T-0040` grade +64 GOTCHAS
  lines to disk, then died at `terminal_reason='max_turns'` (61 turns)
  BEFORE its commit/rebase/push step. Swing's 11:00 slot then found two
  tracked modifications and had to stop. Diagnose authorship before judging:
  `jobs.terminal_reason` + `completed_at` on the sibling's job id (quoted in
  its own ledger entry header) vs the files' mtimes — matching minutes means
  cap-stop orphan, not a human mid-edit.
- Corollary: `status='completed'` + `terminal_reason='max_turns'` is the
  *orphaned-write* class — the work is complete on disk but unpublished, so
  per atlas CLAUDE.md rule 7 it does not exist. Never "help" by committing
  it: a `git add -A`/`commit -a` sweeps a sibling's unattributed grade into
  your `Swing-Grade:` footer, and `git rebase` refuses a dirty tree anyway,
  so the only paths are stash (= cleaning another loop's state, forbidden)
  or STOP. Stop, and hand the owner the one-line unblock.
- Do not write your own learnings into the atlas clone while reporting it
  dirty — that adds dirt you also cannot commit. Append them to this
  server-side GOTCHAS instead; `sync-learnings.sh` publishes it hourly to
  `origin/runtime-learnings`. Prod main commits are guarded, so do not
  commit here either — just leave the edit for the sync.
- G-0007: "drop it from `env_required`" is NOT a psql act, and telling the
  owner it is will waste their edit. The swing payload is declared in
  **server code** — `scripts/seed-schedules.sh:143-146` — and the script's
  `upsert` does
  `job_payload = COALESCE(EXCLUDED.job_payload, schedules.job_payload)`,
  so a **declared payload WINS** and a hand-edited `schedules.job_payload`
  is silently reverted at the next deploy (seed-schedules runs every
  `server-deploy`, step 3b). Dropping `env_required` is therefore an INV-4
  ai-server commit. **`paused` is absent from that `DO UPDATE` set**, so
  `paused = true` DOES survive re-seeding — the "park the lane" option is
  durable where the "drop the key" DB edit is not. Always recommend
  provisioning the token into `~/Documents/repos/atlas/.env` first: zero
  code, zero deploy, zero review gate.
- G-0007: the frozen SPY/BIL pair is **not reconstructible** when the worker
  is down, so don't go hunting for a benchmark table. `spy_close`/`bil_close`
  are **in-row columns of `swing.equity_curve`**, written by the swing worker
  at each equity snapshot, and SPY/BIL exist in neither `public.assets`
  (0 of 68 symbols) nor `public.candles`. A deferred worker kills the
  numerator and the comparator in one stroke, which makes the skill's "a
  grade without the pair is invalid" rule unsatisfiable by construction.
  The sanctioned form is "undefined at N = 0 funded days", quoted WITH the
  row count — that is a different statement from a grade that failed to pull.
- G-0007: there is a SECOND failure mode beside the 08-17 governor-dark
  class, and it looks identical in `swing.*`: **alerted-and-unanswered.**
  Always pull `notifications` (`notice_kind`, `severity`, `status`,
  `attempts`) before writing "the owner may not know" — G-0001…G-0006 all
  leaned on non-awareness, and G-0007 measured 13 of 14 notices `sent`
  (1 failed-then-resent), a `critical` R18 DM on every market day, and the
  watchdog 5/5 days, against zero owner action. Once delivery is proven the
  finding changes shape: it is no longer a monitoring gap, it is an
  unanswered decision, and the right output is a forced explicit choice
  (provision / park / accept) rather than a re-raised alerting DR.
- G-0007 corollary: one root cause can bill the owner **three DMs per market
  day** (07:15 schedule-monitor `ops_alert`, ~08:40 `schedule_deferred`
  one-per-project-per-UTC-day, ~11:00 R18 `ops_alert` critical). Count them
  before praising alert coverage — the R18 counter measures a lane that is
  deliberately deferred, so its `critical` severity stops discriminating
  "broken" from "parked", which is how a channel dies before it matters.
- `schedule-monitor` printing `schedule_deferred_24h=0` while still emitting
  4 DEFERRED findings is CONSISTENT on a weekend, not a monitor failure: the
  24h counter reads the deferral stream (last firing Friday) while the
  findings read last-deferral-ever. Don't file it.
- G-0008: the deferral stream's JSON is written by `json.dumps`, so the field
  is `"ts": "` **WITH A SPACE**. `grep -c '"ts":"'` returns **0** on a file
  with 76 events — a textbook false zero, and the one the 529 guard exists to
  catch. Parse with `json.loads` per line, never a packed-colon grep.
- G-0008: **529-as-completed happened again, fleet-wide, and this is now a
  measured class not a legend.** The 2026-11-23..30 subscription-login lapse
  wrote **105 jobs** as `status='completed'`, `terminal_reason='error'`.
  Trace it through `src/runner/schedule_adherence.py`: `_TERMINAL` *includes*
  `completed`, and the streak loop breaks on the first non-`failed` terminal
  row ⇒ `FAILURE_STREAK` cannot fire; a job row exists for every slot ⇒ `DARK`
  cannot fire; the rows are terminal and minutes old ⇒ `STUCK` cannot fire.
  Every branch falls through to `"ok"`, so the watchdog printed
  `OK 44 schedules` on each of the four days the server completed **zero**
  jobs. Corollaries for any governor: (a) **never grade liveness from
  `status` alone — always pair it with `terminal_reason`**; (b) `grep -c
  'FINDING DARK' volumes/logs/schedule-monitor.log` = **0 in 72 runs since
  2026-09-01**, so a quiet monitor log is not evidence of health; (c) a
  data-repair commit that rewrites `jobs` does NOT fix the detector — check
  whether `_TERMINAL`/the branch conditions changed before believing a
  recurrence would be caught.
- G-0008: a retroactive `jobs` rewrite makes the past **unreplayable**, and
  replay will silently lie in the *healthy* direction. Replaying the unchanged
  detector over post-rewrite rows yielded 9 `FAILURE_STREAK` (as-of Nov 26)
  and 27 `DARK` (as-of Nov 30) that the live runs provably never emitted.
  Always validate a replay harness by reproducing the **most recent live run**
  exactly before trusting any historical as-of result. The only surviving
  record of the original status was the **per-job**
  `volumes/audit_log/<job_id>.jsonl` (`job_completed` + a `note` describing the
  reclassification) — that file, not `jobs`, is the forensic source of truth.
- G-0008: `credential_canary` is the one control that caught the auth lapse
  (critical, 4/4 days, all `sent`) **because it exercises the credential
  instead of reading job status**. Credit it explicitly, and note the general
  lesson: status-derived monitors share a single point of failure with the
  thing they monitor; behavioural probes don't.
- G-0008: host death ⇒ **total** alert silence. Notices of any kind between
  2026-11-26 12:00 ET and 2026-11-30 14:45 ET = **0**, because every alerter
  (watchdog, canary, R18, notify outbox) is on the host. When grading a dark
  window, always run the `notifications` zero-count for the window — "0 notices"
  is the cleanest single proof that DR-0013's off-host deadman is required, and
  it converts the recommendation from argument to measurement.
- G-0008: `last reboot` with **no paired shutdown** + **zero `pmset -g log`
  entries for the gap days** = unclean host death. Note that `pmset`'s log is
  itself truncated at the boot (earliest entry = boot time), so "no entries"
  is expected and is the *positive* signal, not a failed pull.
- A clean `git status` in the shared clone is worth a sentence when a prior
  grade reported dirt: G-0006's untracked `AGENTS.md`/`.agents/`/`.codex/`
  were tracked by commit `a89688d` (2026-11-21, a pm-edge Codex-mirror
  commit), not by a human cleanup. Check `git log --since=<prior grade> --
  <paths>` before carrying a housekeeping note forward.
- G-0009 **REFINES the dirty-tree stop rule — do not forfeit a cycle you could
  have published.** The real gate is **divergence that requires a rebase**, not
  "dirty tree" per se. The 2026-11-01 precedent stopped because `git rebase`
  refuses a dirty tree — true, but a rebase is only *needed* when the branch has
  diverged. On 2026-12-13 the same cap-stop orphan was present (sibling
  `atlas-trader-evaluate` job `5613d5f9`, `max_turns`/61 turns, finished T-0063
  on disk) **and the grade still published**, because `git fetch origin` showed
  `origin/master..HEAD` = 0 **and** `HEAD..origin/master` = 0. Procedure when
  you find a sibling's orphan: (1) diagnose authorship (job `terminal_reason` +
  `num_turns` vs file mtimes to the minute); (2) `git fetch` and check BOTH
  directions; (3) if level → `git add <your one path>` (never `-A`), commit,
  re-check level, push; (4) if diverged → STOP, because the rebase is genuinely
  blocked. Verify afterwards that `git status --porcelain` still shows the
  sibling's files unchanged — leaving the orphan intact is the point, and the
  unpublished sibling grade is itself an owner-attention item to report.
- G-0009: **each atlas sub-project has its OWN `.venv`** (`swing/.venv`,
  `trader/.venv`, `tradingcore/.venv`, … 12 of them) and the ROOT `~/Documents/
  repos/atlas/.venv` is NOT the one for swing. Running `python3 -m pytest` from
  `swing/` fails collection with `ModuleNotFoundError: No module named
  'tradingcore'`, and the root venv fails with `No module named 'yaml'` — two
  different false "harness regression" findings, from a harness that is fine.
  The correct invocation is `cd swing && ./.venv/bin/python -m pytest -q`
  (139 passed in 0.74s). Resolve an unexpected harness break against the
  interpreter BEFORE filing it; a governor that cries regression burns its own
  credibility on the findings that matter.
- G-0009: `credential_canary` **only emits on failure**, so **zero notices in a
  window is the HEALTHY reading**, not a dead canary — the inverse of how you
  read `schedule_deferred`. Lifetime is 4 rows, all 2026-11-23..26. Cross-check
  it against the `jobs` count of `terminal_reason='auth_expired'` for the window
  (0 = agree) rather than treating the silence as unproven either way.
- G-0009: when grading a window that follows a bad one, **re-measure the prior
  grade's P0 in CODE, not in the ledger.** DR-0017 was filed 2026-12-06; seven
  days later `src/runner/schedule_adherence.py:23` still read
  `_TERMINAL = {"completed","failed","cancelled"}` and
  `git log -1 -- <that file>` still pointed at `6a1ece8` (2026-10-21), i.e.
  *before* the finding existed. A data-repair commit is routinely mistaken for a
  control fix — `git log` on the detector file is the one-command discriminator.
