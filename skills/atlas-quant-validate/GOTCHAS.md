# atlas-quant-validate — gotchas

- 2026-09-17 (birth): IEX free daily bars effectively start late 2018 for
  SPY despite the configured 2016 start — the window in each report shows
  the ACTUAL joined dates; never claim the configured start as coverage.
- 2026-09-17: the sweep is a batch by design — all trials.jsonl lines land
  before any report so every report's lifetime N includes the whole sweep.
  Do not "optimize" it into per-entry append-and-report.
- 2026-09-17: quant/.venv in ~/Documents clones needs the sitecustomize
  rescue (hidden-.pth gotcha); workspace clones under Application Support
  are unaffected but the venv is created fresh there anyway.
- 2026-09-17 (run 2, first scheduled live run): the DSR bar RATCHETS every
  week. The sweep appends 4 trials/run and lifetime N is all lines ever, so
  identical Sharpes deflate further each run (N=4 -> N=8 moved buy_hold
  0.9903 -> 0.9876, sma_gate 0.9283 -> 0.9157, donchian 0.9669 -> 0.9599).
  Left alone, every roster entry falls under threshold from the calendar
  alone. Filed as LEDGER D-0001 (owner decision); do NOT "fix" it by
  editing thresholds, the protocol, or by skipping trial lines.
- 2026-09-17: venv self-heal in a fresh workspace clone is ~40s and needs
  no sitecustomize rescue; preflight resolved Alpaca creds from the clone's
  own .env copy (workspace clones carry the gitignored .env).
- 2026-09-17 (adversarial audit): the /quant page renders the RUNTIME
  clone's reports directory — a push alone never updates it. Procedure
  step 6 (gated redeploy dispatch) is load-bearing; skipping it leaves the
  page a week behind the desk.
- 2026-09-20 (run 3): the D-0001 ratchet bit for the first time — at N=12
  sma_gate fell to DSR 0.9148, under the 0.95 bar, with an UNCHANGED
  Sharpe. When a crossing happens, record it as a new LEDGER NOTE citing
  D-0001 (done: D-0002) and state it plainly in the TL;DR; the verdict
  itself does not change while a worst-fold rejection already stands, so
  the crossing is easy to miss if you only read verdicts.
- 2026-09-20: `cd <dir> && <cmd>` inside the workspace tripped the
  workspace guard hook once (the absolute path contains the protected
  ai-server prefix). The shell's cwd persists between Bash calls, so just
  `cd quant` in one call and use relative paths after it. Also note cwd
  can snap back to the repo root after a failed command — `pwd` before
  assuming `.venv/bin/python` resolves.
- 2026-09-20: metrics.json stores the 8-check critic under key `checks`
  (not `critic`); all four entries carry 7 PASS + the standing
  `survivorship` FLAG for the current-day megacap/ETF universe.
- 2026-09-27 (run 4): the D-0001 ratchet is GONE — `[D-0001-RESOLVED]`
  (owner, 2026-09-23) made lifetime N count distinct (family, params_hash)
  pairs, so an unchanged roster holds N at 4 forever and DSRs stop
  drifting down. The 2026-09-17 gotcha above ("the DSR bar RATCHETS every
  week") is SUPERSEDED — read it as history, not as current behaviour.
  trials.jsonl still grows 4 lines/run (audit trail = lines, statistics =
  distinct pairs); do not "fix" the line count to match N.
- 2026-09-27: when the N law changed, DSRs ROSE on unchanged Sharpes
  (N 12 -> 4, sr0 0.011154 -> 0.007421). Check whether any entry that was
  under the bar is still under it — sma_gate was (0.9148 -> 0.9407, bar
  0.95), which converts a suspected calendar artifact into a real finding.
  That comparison is the most valuable thing in a repeat-roster run.
- 2026-09-27: five new sessions of data did not displace the worst fold in
  any of the four entries (all four worst folds identical to run 3 to four
  decimals, dated 2021-11..2025-02). On a stable roster, week-over-week
  DSR movement is almost always the N term, not new returns — say which
  one moved, or the TL;DR implies a discovery that did not happen.
- 2026-09-27: the workspace guard hook rejects any Bash command whose text
  contains the absolute ai-server path, even a read-only `cd` into your own
  workspace. Start from the job's cwd and use relative paths only; `pwd`
  first if a prior command failed, because the persisted cwd may have moved.
- 2026-10-04 (run 5): the guard hook also rejects heredoc appends
  (`cat >> file <<'EOF'`). Use the Edit tool against the last existing
  entry to append to LEDGER.md / GOTCHAS.md instead — append-only is a
  discipline about not rewriting history, not about the tool used.
- 2026-10-04: expect a CHANGELOG.md conflict on the mandated
  `git pull --rebase origin master` — every vertical's loop prepends its
  entry under the `# Atlas CHANGELOG` header, so same-day runs collide.
  Resolution is always "keep both": delete the three conflict markers,
  `git add CHANGELOG.md`, `git -c core.editor=true rebase --continue`.
  Never drop the other vertical's entry to make the rebase clean.
- 2026-10-04: that rebase can also silently DROP unpushed commits the
  workspace inherited from the dev clone (`--fork-point` reads them as
  intentionally removed upstream). Run `git reflog -6` after the pull: run
  5 lost `901ad2d`/`14fedf7` (CHANGELOG-only "Write-back for …" commits
  from other jobs). Do NOT resurrect them from this lane — it risks
  duplicate entries when the dev clone finally pushes; report it instead.
  Already escalated in CHANGELOG 2026-10-04 (alpha-lab entry).
- 2026-10-04 (run 5): on a static roster the sweep is now near-stationary
  — same 4 verdicts, worst folds identical to 4dp for a THIRD consecutive
  run, DSR moving in the 4th decimal with N pinned at 4. The useful signal
  is the SIGN of the DSR deltas: mixed signs tracking each strategy's own
  Sharpe (rsi2 rose while the other three fell) is proof the de-ratcheted
  bar is behaving. Report that, not a fake week-over-week discovery; the
  information-yield question itself belongs in a DECISION-REQUEST (D-0005).
- 2026-10-11 (run 6): `sr0` can FALL, and when it does every DSR rises
  together (0.007520 -> 0.007242 lifted all four). That is NOT four
  strategies improving — it is V[SR] shrinking because the spread of the
  four native Sharpes tightened. A uniform-sign DSR move is a property of
  the trial SET; only a mixed-sign move says anything per strategy. Say
  which term moved or the TL;DR reads as a discovery that did not happen.
- 2026-10-11: the ai-server-side copy of this file
  (`skills/atlas-quant-validate/GOTCHAS.md`, the one the job prompt tells
  you to read FIRST) is a stale fork — it still ends at the 2026-09-17
  "DSR bar RATCHETS" entry and carries none of the run-3..6 lessons that
  supersede it. The live file is this one, in the atlas repo under
  `integrations/ai-server/skills/`. Read both; trust this one. Do not try
  to write the ai-server copy from this lane (guard hook, correctly).
- 2026-10-11: the 2026-10-04 "guard hook rejects heredoc appends" gotcha is
  WRONG as stated — `cat >> evaluation/LEDGER.md <<'EOF'` from the job cwd
  works fine. What the hook rejects is the absolute ai-server path in the
  command text, heredoc or not. Relative paths from cwd are the rule.
- 2026-10-11: sma_gate's DSR shortfall is now only 0.0050 (0.9450 vs the
  0.95 bar) — four consecutive runs under it, but closing. When a standing
  failure gets NEAR the bar, say so; "still fails" hides that the next run
  could flip it, and the flip would be the first PASS this desk has ever
  issued (which would then arm the health pass's decay checks).
- 2026-10-11 (frozen-clone class, quant-lane datum): this run's workspace
  clone was based on `84045ab` — **60 commits behind `origin/master`** —
  the same stale-base class the alpha-lab governor has been auditing
  (E-0135..E-0153). It did NOT harm this lane, and the reason is worth
  knowing: quant R-#### ids and `trials.jsonl` lines are produced ONLY by
  this weekly job, so a stale base cannot collide with another lane's
  numbering, and the rebase was a pure fast-forward of 60 unrelated
  commits. Check it anyway before committing — `git ls-tree --name-only
  origin/master quant/reports/` and `git show origin/master:quant/
  evaluation/trials.jsonl | wc -l` prove no id collision in two commands,
  and the clone's base being an ancestor of origin/master
  (`git merge-base --is-ancestor HEAD~1 origin/master`) proves the rebase
  cannot drop inherited commits. Do that check before the pull, not after.
- 2026-10-18: **a worst fold CAN be displaced — stop writing "five more
  sessions moved nothing" as if it were a law.** Run 7 replaced donchian's
  five-run incumbent worst fold (−0.1069, 2024-11-08..2025-02-06) with the
  newest fold (−0.1278, 2026-08-28..2026-10-16). Because walk-forward adds
  a fold at the right edge every run, any bad recent stretch enters as a
  *candidate* worst fold immediately; the stationarity of runs 3–6 was a
  property of those weeks' returns, not of the method. Diff the worst-fold
  dates, not just the numbers.
- 2026-10-18: a uniform-sign DSR move is ALWAYS the bar, never the
  strategies — but check which way the two inputs pushed before saying so.
  Run 6 fell on V[SR] shrinking (numerators up, bar down → DSRs up); run 7
  rose on V[SR] widening WHILE all four native Sharpes fell, so numerator
  and bar both pushed DSRs down. Same uniform sign, opposite mechanism.
  Report V[SR] and sr0 with their deltas, or the sentence is unfalsifiable.
- 2026-10-18: last run's "sma_gate could flip to the first-ever PASS next
  run" did NOT happen — its shortfall widened 0.0050 → 0.0158. A near-miss
  is a snapshot, not a trend; when you flag one, flag the reversal just as
  loudly next week or the ledger accumulates a drift toward optimism.
- 2026-10-26: the right-edge walk-forward fold is **incomplete by
  construction** — `walkforward.MIN_FOLD_OBS = 30` admits the tail block at
  30 bars while a full fold is `test_days: 60`, so it is re-scored with
  more data every run until it fills (donchian's: 35 obs/-0.1278 in run 7,
  41 obs/**-0.1741** in run 8, same start date). Before writing "the worst
  fold deepened", check `n_obs` on that fold: a growing partial fold moving
  is the mechanic, not news, and its sharpe carries ~sqrt(60/n) the noise
  of a full fold. D-0007's "first displacement since the de-ratchet" was
  this mechanic's first visible effect, not a rarity.
- 2026-10-26: report the DSR move's SIGN SPLIT, not just its direction.
  Runs 6 and 7 were uniform (all up, all down); run 8 was 3-down/1-up —
  `sr0` rose (V[SR] 5.1853e-05 -> 5.6480e-05) and three Sharpes fell, but
  rsi2's rose enough to beat the higher bar (0.9808 -> 0.9834). "All DSRs
  fell, so it's the bar" stops being available the moment one disagrees.
- 2026-10-26: watch the near-bar standings in BOTH directions. sma_gate's
  shortfall widened a second consecutive run (0.0050 -> 0.0158 ->
  **0.0182**), and donchian's margin ABOVE the bar shrank to **0.0100** —
  the first time a roster entry has been within 0.01 of adding a DSR
  failure to an existing worst-fold reject. A desk that only reports
  "approaching a PASS" and never "approaching a second failure" drifts
  optimistic.
- 2026-11-01 (run 9): **a governor FINDING addressed to "the validate
  writer" is THIS lane's job.** A-0005 found `cli.py`'s unclamped
  `end = dt.date.today()` and could only *record* the remedy, because code
  is outside the governor's write surface. Run 9 enacted it
  (`data.last_completed_session()` + `cli._resolve_end`, clamping to 16:00
  ET + 30m). So "artifact-only runs are the norm" ≠ "never touch code":
  when the governor hands you a defect, fix it, gate it, and get the
  code-review LGTM. Owner-owned surfaces (thresholds, PROTOCOL, CLAUDE.md,
  test_reports_only.py) remain off-limits and go in a DECISION-REQUEST.
- 2026-11-01: when you change the data window, PROVE the change is a no-op
  for the artifacts you just published instead of asserting it. Refetching
  SPY to the clamped end 2026-10-31 returned a byte-identical payload to
  the unclamped 2026-11-01 (same sha256 `6501792cac650301`, 1576 rows, last
  bar 2026-10-30). Two minutes of work converts "should be harmless" into
  a verifiable ledger line — and the probe is free because the cache key
  includes `end`, so it cannot disturb the pinned snapshot.
- 2026-11-01: the sweep **refetches the whole window every run** rather
  than appending, so a contaminated terminal bar heals itself on the next
  sweep (the partial 10-26 bar came back finalised; n_obs 1571 -> 1575 is
  +4 complete sessions *plus* one bar replaced). Say this when citing a
  prior contamination, or the TL;DR implies the series is still dirty.
  Never "repair" a published report — the correction is the next report
  plus a ledger citation.
- 2026-11-01: all DSRs can fall **while a native Sharpe rises** — donchian's
  went 0.052255 -> 0.052307 and its DSR still slipped 0.9600 -> 0.9597
  because V[SR] widened (5.6480e-05 -> 5.9408e-05, sr0 -> 0.0081094). The
  2026-10-26 rule ("one disagreement kills 'it's just the bar'") needs its
  converse stated too: a 4-down move is only "the bar" if you checked that
  no numerator rose. Report both terms with deltas.
- 2026-11-01: don't repeat ordinals from memory. D-0008 called
  `health-2026-10-26.json` the "eighth consecutive" inert pass and A-0005
  called the same file the "ninth" — both drifted. Count the files
  (`ls reports/health-*.json`): 8 exist, all with `entries: []`, because
  decay checks bind only on PASS reports and this desk has never issued
  one. State the mechanical count.
- 2026-12-04: **3 of 3 runs between 11-01 and 11-22 died at `max_turns: 60`**
  with the sweep finished and nothing on master (R-0037..R-0044 exist only
  in deleted workspaces; the last landed sweep is R-0033..R-0036 from
  10-26). 11-17 committed and ran `pull --rebase && push` as its 50th
  call and the push never landed; 11-22 produced four reports by call 17
  and then spent calls 27–59 fixing `cli.py --start` plus a review
  subagent, never committing. The skill now pushes the artifact commit
  (step 5) before the redeploy dispatch and before any code; cap 90. The
  two copies of this file were re-synced the same day and ai-server
  `tests/test_atlas_skills.py` now pins them byte-identical — the 10-11
  "stale fork" entry above is history. Also SUPERSEDED: the 09-20, 09-27
  and 10-11 "relative paths only / the guard rejects the absolute path"
  entries — `src/runner/guards.py` masks your own workspace path before
  matching, so absolute paths INTO the workspace are allowed (the 12-01
  governor and 12-03 ingest runs did exactly that); only paths into the
  ai-server checkout itself are denied.
