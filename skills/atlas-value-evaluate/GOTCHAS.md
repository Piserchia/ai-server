# atlas-value-evaluate GOTCHAS

- Process compliance dominates: a great return with a gate violation is a
  FAIL week (that ordering is the product).
- Regime annotation is mandatory — a melt-up lag is expected behavior;
  grading it as failure is the documented mistake to avoid.
- STOP_READING thresholds are deterministic; do not soften them with
  judgment. You recommend; the owner decides.
- value.grades insert AND ledger append — both, always.
- **At N=0 the step-1 row checks are VACUOUS — read the gate CODE too.**
  Empty `value.theses` makes every compliance query return 0/0/0, which
  looks like a clean week and is actually no evidence at all. G-0002 found
  an *armed* violation only by reading `value/theses.py`: with the earnings
  feed dark (`weekly.py` hardcodes `next_earnings=None`), the veto branch is
  skipped, yet `theses.py` still writes `evals["earnings_veto"] = "pass
  (expiry precedes next report)"` for every `msp` card. A dark feed emitting
  a specific pass string is false provenance, not a missing caveat. When the
  tables are empty, grep the gate writer for unconditional `evals[...] =
  "pass..."` assignments and report them as latent-but-armed.
- Corollary for the owner recommendation: when a vertical is blocked on
  credential A but a compliance defect is armed by missing credential B,
  say so explicitly — provisioning A alone can be strictly worse than the
  blocked status quo. Order the provisioning; don't just list the gaps.
- Distinguish a silent worker from a dead server before calling liveness.
  Per-day counts across ALL skills in the ai-server `jobs` table settle it
  in one query; G-0002's two "missed" slots were a 3-day server-wide outage
  (0 jobs/day vs 25–68 either side), not a value-worker defect.
- The ledger's `G-####` sequence is SHARED with the research protocol's
  cycle grades (G-0001 was a research-card grade). Read the existing
  `^## \[` headers and take the next free number — don't assume governor
  grades have their own counter.
- `volumes/telemetry/schedule_adherence.json` reports a never-ran schedule
  as `"status": "ok"` with `"observed_job_at": null` — it will NOT flag a
  governor that has never fired. Read the `jobs` table directly for
  liveness; the watchdog is corroboration, not evidence.
- **`jsonb` silently eats duplicate keys — read the row back after inserting.**
  G-0006's `value.grades` payload used `"bar"` twice inside `stop_reading`;
  Postgres kept the last and dropped the other threshold with no error. Always
  `SELECT payload->'…'` the fields you care about after the INSERT, and if you
  repair your own row, declare the repair in the ledger entry rather than
  fixing it quietly.
- **Do not inherit a predecessor grade's claim about the code — re-read the
  call site.** G-0004 recorded the SPY/200-DMA regime leg as "Tradier-gated and
  therefore unobtainable"; it is `self._data().get_daily_bars` (Alpaca,
  credentialed and working). The Tradier call is the line *above* it. A prior
  grade is evidence about the prior grader, never about today's code. The
  regime annotation is mandatory — if a leg looks unobtainable, try to fetch it
  before writing that it cannot be.
- **Audit gate writers for the SILENT skip, not just the false `pass`.** The
  `msp` branch of `theses.py:gate()` declares its own blindness
  (`evals["sizing"] = "portfolio-blind: …"`); the `long` branch is
  `if kind == "long" and pv:` with **no else**, so a missing portfolio writes
  nothing and the card's gates blob reads as "cap checked, not breached". Grep
  every gate branch for a guard with no else — absence-by-silence is the same
  provenance defect class as a false `pass`, and it is harder to see.
- **Read the week's worker job summaries, not only the `value.*` rows.** A
  worker that correctly declines an owner-surface change and "routes the
  decision to the governor" has no write surface on `evaluation/LEDGER.md` —
  if the governor does not file the DR, the finding evaporates. G-0006's
  DR-0006 item 3 existed only because the Monday theses job summary was read.
- **Verify apparent dead code before filing it.** `weekly.py:285` hardcodes
  `"regime_breaker_on": False` with a comment claiming it is applied upstream;
  it is (`weekly.py:211` converts the card to a half-slug `long`), so the
  `theses.py` regime-FAIL branch is unreachable *by design*. That was one read
  away from being a false finding in a grade.
- **If you are an escalation child, find out what your parent already did
  BEFORE re-running anything.** G-0007's session timed out at 30 min *after*
  inserting `value.grades` and appending the ledger, but *before* committing.
  Re-grading from scratch would have double-inserted the week. Check in this
  order: `select id, week, verdict, ts from value.grades order by ts desc`
  (did the row land?), `tail` the parent's
  `volumes/audit_log/<parent>.jsonl` (where did it die?), and
  `git status --short` + `git diff` (what is sitting in the tree?). The
  parent job id is in the audit log's `escalation_spawned` event.
- **A timed-out session leaves FALSE past-tense claims in the record.**
  G-0007 §8 and its `value.grades` payload both stated "staged ONLY
  value/evaluation/LEDGER.md" and "wrote my CHANGELOG entry" — neither had
  happened; the session died *reading* the CHANGELOG it claimed to have
  written. The grade's *analysis* was complete and correct; only its account
  of its own wrap-up was fiction, and nothing in the DB would ever have
  contradicted it. Two rules follow: (1) never narrate wrap-up actions in the
  past tense before performing them — write that section last, after the
  commit; (2) as the child, verify the parent's self-reported process claims
  against `git diff --cached` and the actual file contents, not against its
  prose. Correct by APPEND (a `[G-####a] COMPLETION + CORRECTION` entry), never
  by editing the predecessor's text — the ledger's rule 3 outranks tidiness.
- **"A prior grade is evidence about the prior grader" applies to your own
  parent job too.** Re-read every load-bearing call site yourself. G-0007's
  F1–F4 all held on re-read, but that is a result, not a reason to skip it.
- **You CAN write a shared file that carries another lane's uncommitted work —
  build the index from HEAD instead of staging the worktree.** `git add -p` is
  interactive and unavailable. Recipe: `git show HEAD:CHANGELOG.md` → insert
  your entry only → write that to the file → `git add` → restore the worktree
  to HEAD + your entry + theirs. The commit then carries zero lines of the
  foreign work and leaves it intact and dirty for its own lane. Verify with
  `git diff --cached <file> | grep -c '<their headline>'` → must be 0. This
  dissolves the false choice between going governor-dark and laundering a
  sibling's output through your commit.
- **Read the composition root, not only the gate — the corollary to the N=0
  rule.** G-0007's lead finding was that `Weekly` has lazy builders for five of
  its seven injected dependencies; `_ivstore()` and `_guards()` were never
  written, so the only production construction (`weekly.py:344 Weekly()`) runs
  permanently blind and the sole `msp` producer is unreachable. Four prior
  grades read the symptom (no cards) as a missing credential. `ruff` had been
  printing the two dangling imports as `F401` the whole time — **run the
  linter on the composition root; unused-import warnings on injected
  dependencies are the signature of this defect class.**
- **78 green tests proved nothing about F1–F4 because no test constructs the
  object.** `grep 'Weekly(' value/tests/*.py` returned nothing. When a suite
  tests every collaborator directly with hand-built dicts, the wiring between
  them is exactly the uncovered seam. Ask "what constructs this in
  production?" before crediting a passing suite.
- **Distinguish "awaiting an owner action" from "structurally unbuildable" —
  the ladder scores them identically.** Five zero-output cycles graded CONCERN
  look the same to an owner whether the cause is an unprovisioned token or
  code that cannot emit the product. That is a real gap in the deterministic
  ladder; say so in the verdict and file it as a DR. Do NOT harden the bars by
  judgment to compensate — that is the mirror image of softening them, and
  equally forbidden. (G-0011 added a fourth state the ladder cannot name:
  **buildable and untrustworthy**.)
- **"Vacuous at N=0" is often an understatement — compute whether the gate can
  EVER fail.** The N=0 rule above says to read the gate code for false `pass`
  strings and silent skips. Go one step further: `grep -n 'ok = False'` the gate
  and trace EVERY site's guard back to the production composition. G-0011 found
  all five sites in `theses.py:gate()` unreachable (`:95` needs a
  `regime_breaker_on` that `weekly.py:285` hardcodes `False`; `:102/:107/:113`
  sit inside `if pv:` and `:128` inside `if kind == "long" and pv:` with `pv`
  permanently `None`). So `gate()` returns `ok=True` unconditionally and
  compliance check #1 is **unfalsifiable at any N**, not merely untested at
  N=0 — a far stronger finding than eight prior grades' "vacuous", and the
  difference matters because it survives the credential landing.
- **Blindness can be an ordering invariant, not a missing credential — grep the
  lazy builder's CALL SITES, not just its existence.** `_psql()` exists and
  works; it has exactly ONE call site (`weekly.py:95`, inside `_ledger()`),
  reached only from `emit()` — strictly AFTER `propose()`'s `:192`
  `portfolio_context(self.settings, self.psql, quotes)`, which therefore always
  receives `None` and returns `mode="blind"`. A builder that exists but is never
  called before its consumer is the same defect class as a builder that does not
  exist (`_ivstore`/`_guards`), and it is invisible if you only check that the
  builder is defined. Corollary: `emit()` recomputes the same gate context after
  the handle exists, so the two evaluations of one card can disagree — and the
  blind one decides emission.
- **Compare the ledger's `## [G-` headers against `value.grades` rows as the
  FIRST query of the run — they diverge silently and nothing reconciles them.**
  G-0011 started with 9 grade entries in the ledger against 6 DB rows. G-0010
  appended 496 lines, ran `\d value.grades` to build its payload, and died
  before the INSERT with `status = completed`; week 2026-10-25 has no grade on
  either surface. An owner reading the table sees a three-week-old vertical; an
  owner reading the ledger sees unbroken cadence; neither view contradicts the
  other. Correct by APPEND (a table of which surface holds which week), never by
  editing the predecessor.
- **`status = completed` WITH `terminal_reason = error` is a real row, and it is
  how a dead governor reports success.** Job `358435e5` emitted
  `Not logged in · Please run /login`, made ZERO tool calls, burned 0 input and
  0 output tokens, recorded `model_served = NULL`, exited in 2.79 s — and is
  `completed`. `result_capture.served_model_violation` did not fire. The honest
  liveness query is `started_at - created_at` (G-0010's lesson) **plus**
  `terminal_reason` **plus** `model_served IS NULL`/zero-usage. Five audit
  events and a 1.8 KB JSONL is itself the tell.
- **A sibling lane's dirty files are not your dirty tree.** The skill says
  "dirty tree → STOP". Scope the test: `git status --short -- value/`. If the
  tracked modifications live in other lanes' paths (G-0011 met
  `trader/evaluation/LEDGER.md` + the trader GOTCHAS), staging by explicit path
  is sufficient and the HEAD-index recipe above is unnecessary — that recipe is
  only for a shared file both lanes write. Verify with
  `git diff --cached --name-only` and leave the sibling's work dirty.
- **A fix the ledger calls "the cheapest single line" can be a no-op — trace the
  proposed fix forward through the SAME unreachability analysis you used to find
  the defect.** G-0011 proved `theses.gate()` unfalsifiable and then recommended
  `weekly.py:192 self.psql → self._psql()` as the first fix. G-0012 traced it
  forward: sites `95/102/107/113` are all inside `if kind == "msp"` and no `msp`
  card is constructible (`ivr` is `None` at `weekly.py:179` and reassigned only
  under `self.ivstore`, which has no builder), and site `128` reduces to
  `slug_pct > sector_cap_pct` = `5.0 > 25.0` because `sector_exposure` is a
  permanently-empty dict. So `gate()` still returns `ok=True` after the fix.
  **Grading your predecessor's finding is not enough; grade its remedy.**
- **Check the config threshold's CONSUMERS before endorsing a fix that makes a
  stale input load-bearing.** `holdings_stale_days: 14` is read by nothing — the
  only matches read or print the *computed* `stale_days`. Flipping the psql
  handle on would have made an 86-day-old snapshot authoritative with no code
  path able to refuse. `grep` the threshold *name*, then check whether each hit
  compares against it or merely formats it.
- **`portfolio_context`'s `stated` branch returns `holdings: {}` too.** So
  "state your portfolio value" does not un-dead the `exit` card
  (`weekly.py:247-256`, the only artefact in the vertical that writes a literal
  `FAIL` into a gates blob) nor the `held` skip at `:200`. When you report that
  an owner action unblocks something, read EVERY return of the function that
  action feeds — not only the branch the action changes.
- **`terminal_reason = max_turns` with `status = completed` can destroy a whole
  cycle, and `workspace_synced` is how you prove it.** Job `2f5af23e` ran
  1143 s / 81 turns / $7.30, sealed a card, appended a trial line, fixed a
  validator `[HIGH]` and left 156 tests green — and committed nothing. The tell
  is `workspace_synced: {"detail": "canonical fast-forwarded from origin"}`:
  the canonical took a commit FROM origin, so nothing came OUT of the clone.
  Corroborate with `git log origin/<branch>..<branch>` + reverse (both empty),
  `git branch -r | grep <job-id-prefix>` (no wip branch) and the absence of a
  `volumes/workspaces/<job>-<project>` dir. Narration that ends "writing the
  close-out" is the signature.
- **`code_review_done` can carry an LGTM for a DIFFERENT lane's commit — read
  the review BODY, not the outcome.** For `2f5af23e` the belt-2 reviewer fired
  48 s after the ff-sync and reviewed `dashboard/atlas_dash/nonfinite.py`
  (Postgres `NaN` equality) — an `atlas-build` commit the value-research job
  never touched. A flag-only belt that diffs a stranger's commit manufactures a
  clean review record for a job that produced nothing. Always diff the review
  text's file names against the job's own narration.
- **`resolved_skill IS NULL` on a scheduled job does NOT mean "never
  dispatched".** It is null until the session resolves the skill, so a freshly
  queued catch-up row looks undispatched. Settle it with
  `select s.name, count(j.id) from schedules s left join jobs j on
  j.schedule_id = s.id and date(j.created_at) = '<day>' group by 1`. G-0012
  nearly filed "theses and monitor were not re-dispatched" as a worker finding;
  both were queued. The wrong version of that finding is a lie about a worker.
- **A catch-up sweep stamps `last_run_at` for every schedule but enqueues ONE
  job per schedule, not one per missed slot.** After the 11-day 11-07→11-16
  outage the four value schedules shared an identical `last_run_at`
  (`2026-11-17 14:33:39.834578-05`) and got 4 jobs for 11 lost slots. Count
  lost slots from the cron expression against the outage window; do not infer
  them from `last_run_at`.
- **The governor's own queue wait is evidence.** `started_at - created_at` was
  2 h 21 m behind 55 catch-up jobs. Report it: a grade written hours after its
  slot is measuring a different tape than its cron implies, and the regime
  table's "settled vs today's bar" choice turns on it.
- **Publish a predecessor's DECLARED-but-unlanded correction yourself, by
  append.** `d65b401d`'s final message said N-0009's §7 timer line and header
  stamp were forward-written and that a published correction was the remedy —
  then it hit `max_turns`. Nothing in the DB contradicts a false timestamp.
  Verify it against git (`git log -1 --format=%cI <commit>`): a header stamp
  LATER than the commit that published the entry is proof. Then correct by
  append, never by editing the predecessor (G-0007a class, now twice in eight
  weeks).
- **Fetch the regime EVEN at N=0 — it is the one leg that can turn "emitted
  nothing" from expected into costly, and it can EXPIRE as a defence.** Every
  grade G-0002..G-0012 could truthfully say the put sleeve was sitting out a
  tape it is *expected* to sit out. G-0013 fetched SPY live and the defence was
  gone: 690.68, **5.74% BELOW** the 200-DMA (732.74), 12wk −10.44%, 4wk −9.10%,
  −11.35% off the 12wk high, VIX 28.44 — the first sub-200-DMA print in the
  vertical's life, i.e. exactly the tape the skill says the sleeve **must win**.
  Recipe (`value/.venv/bin/python`): `tradingcore.alpaca_data.DataClient`
  `.get_daily_bars(['SPY'], today-400d, today)` → sort by `t[:10]`, `sma200 =
  mean(closes[-200:])`; `tradingcore.fred.fetch_vix()` → `(vix, date)`. Then
  **compute the vertical's own breaker through the real code path**
  (`weekly.py:120-121`): `breaker_on = (SPY < sma200) and (vix_stale or vix >
  screen.yaml regime_breaker.vix_level)`. Do not assume a down tape disables the
  put sleeve — at VIX 28.44 vs a 30.0 level the breaker was **OFF**, so puts
  were *permitted* with 1.56 points of headroom, which is what made the silence
  chargeable rather than designed.
- **Grade the remedy's SUFFICIENCY CLAIM, not just the remedy.** G-0012 traced
  its predecessor's fix forward and proved it a no-op (already in these
  GOTCHAS), then asserted a "minimum sufficient set" of its own. That assertion
  is also a claim about code and also failed: `pv` is **quote-derived** —
  `theses.py:88 pv = portfolio.get("value_usd")` ← `weekly.py:281
  pctx.get("value_usd")` ← `holdings.py:47 "total or None"` ← `holdings.py:37
  px = quotes[sym]["last"]`. With Tradier dark every `px` is 0, `total` is 0.0,
  `total or None` is **None**, so `if pv:` is False and the five `ok=False`
  sites stay unreachable *after the whole filed fix set lands*. Trace scalars to
  their SOURCE, not to the function that returns them.
- **`x or None` on an accumulator is a blindness amplifier — grep for it.**
  `holdings.py:47` turns a legitimately-zero total into `None`, which then reads
  downstream as "no portfolio" rather than "portfolio worth 0 priced by a dark
  feed". The two are indistinguishable at the consumer.
- **Check whether a FAIL site is dead by ARITHMETIC, not only by guard.** The
  unreachability analysis in these GOTCHAS stops at guards (`if pv:`,
  `if kind == "msp"`). Go further and substitute the config constants: site
  `theses.py:128` is `used + slug > pv*sector_cap/100` with `used = 0.0`
  (`sector_exp` is `{}`), `slug_pct: 5.0`, `sector_cap_pct: 25.0` ⇒
  `0.05·pv > 0.25·pv`, **false at every pv**, and `0.025·pv` under
  `half_slug_pct`. So the `long` sleeve — the only sleeve that can emit — has no
  reachable FAIL under ANY combination of the filed fixes. A guard-only analysis
  reports this site as "merely blocked on `pv`".
- **Apply the unfalsifiability test to YOUR OWN ladder, not only to the code.**
  All three STOP_READING legs are unreachable by a vertical that emits nothing:
  legs 1-2 are functions of the governor's own verdicts over checks that are
  vacuous (3 of 4) or unfalsifiable (compliance #1), and leg 3 needs a 12-week
  shadow return, which needs `shadow_curve` rows, which need emitted cards. In
  G-0013 leg 3's *regime* precondition became **armed for the first time ever**
  and the return term was still undefined. A vertical that cannot emit can never
  trip the escalation built to catch a vertical that performs badly. Report it;
  do **not** invent a bar to compensate — that is hardening by judgment.
- **Write §8 (the wrap-up) as a SECOND COMMIT.** The rule "never narrate wrap-up
  in the past tense before performing it" has an obvious mechanical solution
  that took seven grades to find: commit the grade + DR, then append a §8 of
  verified-state-only and commit that. Two commits, zero forward-written claims,
  and the predecessor-correction rule is never engaged against yourself.
- **Stamp the header from `date -u` BEFORE writing the body.** That guarantees
  header < commit — the conservative direction. G-0012 filed the forward-stamp
  defect as DR-0016 item 5 against N-0009, published the correction, and then
  shipped a header `2m57s AFTER` its own publishing commit `ea9a88f`. Check your
  predecessor with `git log -1 --format=%cI <commit>` every run; it is now 3
  instances in 9 weeks (G-0007a, N-0009, G-0012). Declare the convention in the
  entry so the next governor can audit it.
- **`psql -v var=... -c "... :var::jsonb"` fails with `syntax error at or near
  ":"`.** Do not fight it. Write the payload to `/tmp/x.json`, then generate a
  dollar-quoted statement to a file and `psql -f`: `print("insert into
  value.grades (week, verdict, payload) values ('<wk>','<v>', $j$" + payload +
  "$j$::jsonb) returning id, week, verdict, ts;")`. The `returning` clause plus
  the GOTCHAS key-count read-back is the whole verification.
- **The ledger's `G-` sequence interleaves governor and research grades — sort
  by the header TIME, not the number.** Governor grades land ~17:00Z Sunday;
  research-card grades land ~13:00-13:30Z Tue (G-0001/0003/0005). At G-0013 the
  file held 13 `## [G-` headers but only **9** governor grades against 8
  `value.grades` rows. Mis-counting here corrupts the "Nth consecutive CONCERN"
  figure, which is the one number the owner tracks.
- **Read the worker job summaries for findings with NO ledger surface — and
  commend good blocked-lane conduct explicitly.** G-0013's F12 (`portfolio_context`
  returns `mode: "holdings"` with `value_usd: null`, `holdings: {}` *and* a
  computed `stale_days` when quotes are dark — false provenance of the
  `earnings_veto` class) existed only in job `38868cc9`'s summary. The same
  summary held the first live-price measurement of the screen and the first
  in-the-wild reproduction of the Stage-2 trap-guard no-op. A worker that
  correctly refuses to touch code in a blocked week produces its entire output
  as prose in a job row; if the governor does not read it and file it, it is
  gone.
- **A catch-up sweep can fire into a still-dead credential and burn its budget
  minutes before auth returns — diff the sweep timestamp against the day's FIRST
  successful job before charging anyone.** G-0014: the 11-30 sweep fired at
  `14:48:09` (identical `last_run_at` on all four value schedules) and the first
  `completed` job that day was `15:07` — a ~19-minute miss that killed 35 of 43
  jobs `auth_expired`, including all four value slots, and left week `2026-11-29`
  permanently ungraded. Nothing re-dispatches a failed scheduled job and
  `auth_expired` is (correctly) in `NO_ESCALATE_REASONS`, so the slot is simply
  gone. Query: `select to_char(created_at,'HH24:MI'), kind, status,
  terminal_reason from jobs where created_at::date='<day>' order by created_at`.
  This is now the 2nd occurrence; the 11-07→11-16 outage produced the first and
  it was mis-read as a counting quirk.
- **Do not file a monitoring finding against a monitor that fired.** Before
  blaming instrumentation for a long outage, read
  `volumes/logs/credential-canary.log`. For the 11-23→11-30 lapse the canary
  alerted on four consecutive days (`rc=2` → `ALERT sent via notify`); the
  duration was an owner-response gap, not a detection gap. Naming that
  distinction is the difference between a true finding and a slander on working
  machinery. (Its `rc=2` text reads `sdk failed to run: ... error result:
  success`, which is confusing but not wrong.)
- **`max_turns` + `completed` does NOT always destroy the cycle — the GOTCHAS
  warning runs both ways, so VERIFY before reporting loss.** G-0014's research
  job `6ed3b894` hit the cap at 81 turns/$7.90 and still landed everything:
  `ad5cccb` on `master`, `git log origin/master..master` and its reverse both
  empty, `trials.jsonl` at 10 lines with `T-0010`, suite 148→174. Check the
  commit AND the artifact's own counter before writing that a capped job
  produced nothing — the inverse error (reporting loss that did not happen) is
  as damaging as missing loss that did.
- **The turn cap silently SELECTS the research agenda, and that is the finding
  the cap's survivors hide.** The 12-01 card survived only by choosing an axis
  with no network, no DB and no EDGAR warm-up (316,008 in-process evaluations in
  0.67 s) after two slots produced nothing. A clean cycle on a cheap axis is not
  evidence the mechanism is safe; say so, or the remedy stops looking urgent.
- **A sibling lane's artifact can CORRECT a predecessor governor's mechanism
  while confirming its conclusion — and the correction can invert the owner's
  fix ORDER.** C-0009 proved G-0013 §2.3's conclusion right and its derivation
  wrong (`theses.py:125` sizes from `cfg["thesis"]["slug_pct"]` and never reads
  the card's `params["slug_pct"]`, so a card declaring `slug_pct: 100.0` is
  gated at 5%). More valuable: its arms measured that the *cheapest* filed fix
  (owner states a portfolio value) arms 3 of 5 FAIL sites but all three on the
  unconstructible `msp` sleeve ⇒ **zero** net binding gates, while populating
  `sector_exposure` takes the emitting sleeve 0 → 22,464 FAILs. Read the
  research lane's `measurement.json` before restating a blockage — the ranked
  unblock is the one genuinely actionable thing this seat can hand the owner,
  and it is not derivable by reading code alone.
- **Grade the ladder's vocabulary too: "slot lost to infrastructure" is a state
  it cannot name.** Week `2026-11-29` scores identically to a graded zero-output
  week, i.e. it does not score at all. That is now the 5th state the
  deterministic ladder conflates (awaiting-owner-action,
  structurally-unbuildable, buildable-and-untrustworthy, zero-output,
  slot-lost). Report it; never invent a bar to compensate.
- **The secrets grep WILL hit your own prose.** A grade naming
  `TRADIER_SANDBOX_TOKEN` (the variable's *name*) or a `tokens=0` liveness
  figure trips `grep -iE 'api[_-]?key|token|secret|password'`. Read the hits
  rather than aborting the commit — and rather than waving them through.
- **The two-commit §8 shape works; it is now 2 weeks clean after 3 forward-stamp
  instances in 9 weeks.** Recipe that holds every rule at once: `date -u` the
  header BEFORE the body → commit grade + DR → append a §8 of verified-state-only
  (commit hash, push state, row id, key read-back, gates) → commit that. The
  predecessor-correction rule is then never engaged against yourself, and the
  header<commit direction is guaranteed conservative.
- **Compliance check #1 matches a SUBSTRING, and the vertical writes that
  substring on purpose — grep every gate writer for literal `FAIL` strings that
  `theses.gate()` never overwrites.** G-0015's lead finding. `weekly.py:252-256`
  builds the `exit` card with `gates={"stage1": "FAIL (that is the point)"}` —
  deliberate and correct prose. `emit()` then **merges**
  (`card["gates"] = {**card.get("gates", {}), **evals}`, `weekly.py:302`) and
  `theses.gate()` writes only nine keys (`earnings_veto`, `regime`, `name_cap`,
  `obligation_cap`, `assignment_stress`, `sizing`, `sector_cap`, `overlap`,
  `wash`) — **`stage1` is not among them**, so the string survives into the
  booked row's `gates` jsonb. `exit` is not `kind == "pass"`, so it takes
  `elif ok:` where `ok` is unconditionally `True` as deployed ⇒ **booked**. Your
  dominating check ("every non-pass thesis carries gates evals with no FAIL")
  then convicts a correct exit notice. Recipe: list the keys the gate writes,
  then grep `build_card(` call sites for a `gates=` literal containing `FAIL`;
  any key in the second set but not the first is a latent self-conviction.
- **Grade the remedy's effect on YOUR OWN verdict machinery, not only on the
  code.** G-0012 established "grade the remedy, not just the finding"; G-0015
  found the next layer. The fix this ledger has recommended since G-0011
  (`weekly.py:192 self.psql → self._psql()`) populates `pctx["holdings"]`, which
  makes the `exit` card reachable, which books the literal `FAIL` above, which
  forces **FAIL** weeks — and two consecutive process violations are
  **STOP_READING**. So the advice the governor has repeated for four grades
  arms the governor to recommend the owner stop reading an advisor whose only
  misconduct was starting to work. Before endorsing any unblock, trace it
  forward into the *grading* path too, not just the emission path.
- **When one worker in a lane loses its output to the turn cap, diff
  `max_turns` across the lane's SIBLING skills before blaming the agent.**
  G-0015: `atlas-value-theses` carries `max_turns: 60` and died at turn 61 at
  its push gate (71 staged doc lines, unrecoverable); `atlas-value-research`
  exceeded 60 turns the same week (63) and landed everything because its cap is
  **120**. Same vertical, comparable work, 2× cap difference. The finding is a
  frontmatter mismatch, not a profligate session — and the wrong version of it
  is a slander on a worker that did real work.
- **A capped session dies at the LAST gate, which is why the loss looks like
  success.** `6528dc2d` ran its secret scan, printed a clean `git diff
  --numstat` (+24 / +47), and was killed before `git commit`. The narration's
  final line is always "now the push gates" — treat that phrasing plus
  `terminal_reason = max_turns` as the signature, then confirm with the three
  negatives (no `origin/wip/<job>` branch, no `volumes/workspaces/<job>-*` dir,
  `workspace_synced` detail = "canonical fast-forwarded from origin").
- **Line counts in a CHANGELOG entry are forward-written claims too.** G-0015's
  CHANGELOG said the ledger append was "+248 lines"; `git show --numstat` after
  the commit reported **+315**. The two-commit §8 shape caught it and it was
  corrected by append. If you must state a diff size before committing, either
  compute it from the staged file or write the figure in §8 instead.
