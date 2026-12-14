# atlas-evaluate — GOTCHAS

> Provenance: born untracked in the production checkout during the first live
> evaluator runs (2026-08-03/04) and rescued into the dev repo 2026-08-07 —
> sync-learnings skips untracked files, so it never published. The
> "2026-08-11" datestamps below are the writing session's error (that date
> hadn't occurred); content kept verbatim.

## Scanner must run AFTER sector research passes, not before (2026-08-11)

The glossary scanner was run at the START of the WP-5 arc and reported GREEN. The arc
then added coverage matrices for commodities, market, and shared sectors — all with
indicator slugs that don't match existing DB glossary entries (parameter-qualified slugs
like `sma-20-sma-50-sma-200` vs generic DB slug `sma`; plus 10+ new terms with no DB
entry at all). The scanner was not re-run before the commit, so the SCORECARD incorrectly
records "scanner GREEN".

**Fix pattern for all future evaluations:** Run the glossary scanner as the LAST step
before writing the SCORECARD entry, not as an early input. If any research passes or
sector expert work is done in the same arc that adds or edits coverage matrices, re-run
the scanner after those matrices are finalized.

## atlas-dash venv needs reinstalling on the dev clone each session (2026-08-11)

The `dashboard/.venv` exists on the dev clone but the editable install may not work via
the `atlas-dash` shebang script if site-packages aren't recognized. Use the full python path:

```
/Users/alfredbot.ai.butler/Documents/repos/atlas/dashboard/.venv/bin/python3 -m atlas_dash.cli gaps --status filed
```

Instead of just `.venv/bin/atlas-dash gaps --status filed`. The module IS correctly
installed but the editable finder sometimes doesn't resolve via the wrapper script. Always
test with `python3 -m atlas_dash.cli` not the script wrapper.

## DATABASE_URL must be set explicitly for atlas-dash CLI (2026-08-11)

The CLI reads DATABASE_URL from environment, not from `.env`. Even though `.env` exists
in the atlas repo root, the CLI does not auto-load it. Pass it inline:

```
DATABASE_URL="postgres://localhost:5432/atlas?sslmode=disable" .venv/bin/python3 -m atlas_dash.cli gaps ...
```

## Paid-only rejections go in PROSE, never in a coverage-matrix table row (2026-08-24)

The skill tells you to record a paid-only rejection with a `DEFERRED — paid-only` note in
the owning sector's coverage matrix. If that sector has no existing row for the thing, the
tempting move is to add one. **Don't add a table row.** The glossary scanner slugifies the
first cell of every `|`-table row in every coverage matrix, so a new row *mints a glossary
slug* — and the evaluator is forbidden from writing migrations, so it cannot define it. This
run added two paid-only rows to `knowledge/stocks/coverage-matrix.md` and flipped the scanner
from PASS to `RESULT: FAIL — 2 undefined terms` (`options-flow-institutional-positioning`,
`smartphone-handset-regional-market-share`) in the same session that was scoring itself on the
scanner. It is the identical defect class that made the 2026-08-10 evaluator's two paid-only
crypto rows cost a builder slot (migration 0039).

**Fix pattern:**
- The thing already has a row → *edit that row's status/notes in place* (this is what the
  crypto `exchange flows` downgrade did — safe, no new slug).
- The thing has no row → append a `## DEFERRED — paid-only` **prose section** with bullets.
  The scanner only reads table first-cells, so bullets are invisible to it. Say plainly why
  no free source exists, and name the LIVE free substitute that partially covers it.
- Either way, re-run the scanner AFTER the matrix edits (see the first gotcha) and before
  writing the SCORECARD — otherwise you grade yourself against a stale result.

## Do not trust a green deploy-gate pytest line (2026-08-24)

`dashboard/tests/conftest.py`'s `pg` fixture calls `pytest.skip()` when neither
`CREW_TEST_DATABASE_URL` nor `DASH_TEST_DATABASE_URL` is set. The deploy environment sets
neither, so ~193 DB-backed tests silently vanish and the gate reports a cheerful
"215 passed, 193 skipped ✅" over a suite that is actually RED. The tell is the passed-count
swinging between CHANGELOG entries (394 in one, 215 in the next) with no test churn between
them. When grading Verification & tests, **run the suite yourself on the dev clone with
DATABASE_URL loaded** — never quote the gate's number.

## Gap triage reference (2026-08-11)

- **platform calibration / options implied probs**: free via Kalshi/PM historical APIs + yfinance options → always triaged; only reject if the specific endpoint is confirmed 404 or paid-only.
- **resolution wording versioning**: always triaged — the text is already in the API response, it's a persistence gap.
- **GDX/GLD slope** and other ETF-based signals: always triaged — yfinance covers all ETF tickers free; no paid sources needed.
- **Futures-based gaps** (ZQ, term structure curves): check if yfinance has the ticker alive before triaging; ZQ 404'd in 2026 (rates_implied DEGRADED). Probe first.

## Triaging a several-hundred-gap sweep (2026-08-24)

The expert-report sweep filed **494** gaps in one 14-day window (188 the window before); the
count is growing and hand-moving each one is not viable inside the turn budget. What worked:

1. Dump `id8|source|title` to a temp file, then classify with an **ordered regex ruleset**
   into ~24 clusters. Order matters: put real-plumbing-defect rules first and the broad
   `not-disclosed` catch-all last, or the catch-all eats genuine work items.
2. Pick **one representative per cluster** to `triaged` and reject the siblings as duplicates
   with the representative's id **named in the reason string**. A cluster of 50 filings is
   one work item, not 50 — the ledger is a work queue, not a tally, and 494 open rows makes
   the next run's triage impossible.
3. Apply one row at a time via `atlas_dash.gaps.set_status`. It deliberately refuses bulk or
   ambiguous idents (an empty ident once matched and moved every open gap).
4. **`set_status` needs the pool initialised first** or every call fails with "db pool not
   initialized" — and it fails 494 times before you notice:
   ```python
   from atlas_dash import db as _db
   _db.init_pool(os.environ['DATABASE_URL'])
   from atlas_dash.gaps import set_status
   ```
5. Dry-run the plan and assert the transition count equals the row count and that the ids are
   unique, before passing `--apply`.
6. Add a fallback branch for "cluster whose representative I just triaged" — its siblings need a
   `duplicate of <rep>` reason, and without the branch the dry-run asserts `unrouted` and you lose
   a turn re-deriving why. Assert `not unrouted` explicitly; a silent unrouted row would otherwise
   be applied with a nonsense reason string.

## A job row with `status=completed` can be a total failure (2026-08-31)

atlas-build job `fad40175` ran **1.4 seconds**, consumed **0 tokens**, stored the summary
`"Not logged in · Please run /login"` — and resolved as `status=completed`. Because it is not a
failure row, no failure trigger fired, no escalation was sent, and self-diagnose never ran. The
loop silently lost a week of build capacity and the only reason it was ever visible is that this
run happened to read durations and token counts.

**When grading builds, never filter on `status`.** Read the shape of the row:

```sql
SELECT id, status, review_outcome,
       EXTRACT(epoch FROM (finished_at - started_at)) AS secs,
       total_tokens, result->>'summary'
FROM jobs WHERE resolved_skill='atlas-build' AND created_at > now()-interval '8 days';
```

A build session under ~60s or with 0 tokens did not build anything, whatever the status column
says. Treat it as a missed slot and file the `[ops]` item.

## `feed_status.last_success` only advances on ALL-symbol success (2026-08-31)

`ccxt:kraken` read STALE for 8 days with `error_count` 1,399 — which looks like a dead feed and was
written up as one last run ("CBETH has no market price"). It was not dead: `last_rows` was 80 and
12 of 13 symbols were polling fine. One failing symbol pins the whole source's `last_success`, so
the staleness signal is source-wide while the defect is symbol-wide.

**Read `last_rows` and `detail` before calling a source dead.** A source that is STALE but still
returning rows is a partial-failure bug (and the correct backlog item is two-part: fix the symbol
*and* make partial success advance `last_success`), not an outage.

## Commit BEFORE the closing rebase, not after (2026-08-31)

The skill says the last commands are `git pull --rebase origin master && git push origin master`.
Taken literally that fails: `error: cannot pull with rebase: You have unstaged changes`. Order is
stage → commit → `pull --rebase` → push. (The opening `git pull --rebase` at the top of the run is
on a clean tree and is fine.)

## Check deploy state by probing routes, not just comparing hashes (2026-08-31)

The existing gotcha says to compare the runtime clone's HEAD against `origin/master`. Do that, but
also probe the web surface on the port from `projects/_ports.yml` (atlas = **8791**, not 3001) and
check the live schema. This run found the combination that a hash diff alone understates: live
schema at migration 0046 while live *code* is three commits behind, i.e. schema leading code with
new schedules about to fire against it. `/portfolio` 200 + `/trading` 404 is the evidence line that
makes "pushed but undeployed" undeniable in a report.

## Shell cwd resets between Bash calls — source `.env` by ABSOLUTE path (2026-09-07)

`cd ~/Documents/repos/atlas && ... ; . .env` fails with `(eval):.:1: no such file or directory:
.env` because the working directory does not persist across tool calls the way you expect. The
failure is **silent in the thing that matters**: with no `DATABASE_URL`, the glossary scanner falls
back to a file-based `defined` set and reported **19 false undefined terms** this run before the
mistake was caught.

Always: `set -a; . "$HOME/Documents/repos/atlas/.env"; set +a` (absolute path), and chain with `&&`
inside one invocation. Sanity-check the scanner's own header line — it prints
`defined terms: N (source: db)`. If it does not say `source: db`, the result is garbage.

## `DASH_TEST_DATABASE_URL=$DATABASE_URL` is not how you run the suite (2026-09-07)

Pointing the test env var at the live DB yields `224 passed, 224 errors` with `RuntimeError: ref...`.
That is **conftest's live-DB guard working correctly** — `_ensure_test_db()` refuses any database
whose name does not end in `_test`. Do not "fix" it and do not report it as a red suite.

`unset DASH_TEST_DATABASE_URL CREW_TEST_DATABASE_URL` and let `resolve_test_db_url()` auto-derive
the sibling `<db>_test` from `DATABASE_URL`. Correct invocation this run: `1 failed, 447 passed`.

## Count coverage-matrix rows with a parser, never a grep (2026-09-07)

Published per-sector denominators had been wrong for at least one run: a naive `grep -c LIVE` counts
`DEFERRED — paid-only` **prose bullets**, section headers and note text as table rows, which is why
08-31 reported crypto 12/21 and stocks 26/32 against true values of 8/16 and 25/28.

Split each line on `|`, take the *status* cell, and match it exactly-equal-to or prefixed-by a status
token. Cross-check with a second stricter parser and hand-verify one sector before publishing. If the
numbers move a lot versus last run, suspect your predecessor's arithmetic before suspecting the repo.

## A gap at `specced` is not necessarily scout-approved (2026-09-07)

The builder trusts `specced` as "researched, probed, ready". But `atlas-refresh-knowledge`'s
matrix-sync can **insert gaps directly at `specced`**, skipping `filed`/`triaged` entirely — the
09-01 run created five that way, one of which (`16785548`, crypto exchange flows) resurrected an
owner-settled paid-only rejection whose matrix row has read `DEFERRED` since 08-24.

When sweeping `specced`, check provenance: a spec block must exist in the sector's `pipelines.md`.
No spec block = it is not really specced, and if the matrix row says `DEFERRED` you are looking at a
policy inversion, not a work item. Route it as a `[pipeline]` fix, not as buildable work.

## Ordered triage rulesets need specific-before-generic — and a per-cluster count check (2026-09-07)

In the 127-gap sweep, `3ab53b90` ("Insider activity not piped — ... would sharpen the OBV
distribution read") was captured by the `obv-subtrend` rule because a gap's *title* often mentions
the indicator it would improve, not the data it needs. Rules must be ordered by specificity of the
**subject**, not by how the text reads: `insider` above `obv-subtrend`, etc.

Never ship on `assert not unrouted` alone — that only proves everything matched *something*. Print
the per-cluster counts in the dry run and eyeball them; a cluster that swelled unexpectedly is a
mis-route. Leave an inline comment on any rule whose position is load-bearing, or the next run will
"tidy" it back.

## Grade the CONTENTS of a pending deploy range, not its size (2026-09-07)

Runtime `ce82c14` vs `origin/master` `6a3425d` looked alarming — 38 files, 65,666 insertions — and
last run's headline finding was exactly this shape. But `git diff --stat` on the range showed it was
**entirely research artifacts**: twelve multi-MB CSVs and dossier prose, no `src/` change and no
migration. That is deploy *lag*, which costs nothing, not deploy *drift*, which is a finding.

Read the range before scoring it. The line that separates the two is: does it contain a migration or
app code? If not, say so explicitly in the scorecard so the next run does not re-raise it.

## The `assistant` schema in this file's example SQL is wrong — check `\d` first (2026-09-14)

Three column names used by the procedure's own example queries do not exist:

- `jobs.finished_at` → the column is **`completed_at`**
- `schedules.cron` → the column is **`cron_expression`**
- `feed_status.status` → there is **no** status column. Derive freshness:
  `CASE WHEN last_success IS NULL THEN 'NEVER'
        WHEN now()-last_success > stale_after THEN 'STALE' ELSE 'FRESH' END`

And in the `atlas` DB the domain tables are **plural**: `assets`, `holdings` (not `asset`/`holding`).
Open with `psql assistant -c '\d jobs'` / `\dt public.*` rather than trusting a remembered column
name; each wrong guess costs a round trip and the psycopg error names the column, not the fix.

## macOS has no `shuf` and no `timeout` (2026-09-14)

Both appear in habit-formed one-liners and both fail with `command not found` on the Mini. Sample a
file with `awk 'NR%36==1'` instead of `shuf -n`; for pytest just run it without a timeout wrapper
(the suite is ~45s). `gtimeout` exists only if coreutils is installed — do not assume it.

## A `completed` job can leave its whole output uncommitted in the shared tree (2026-09-14)

The 09-13 `atlas-value-evaluate` job wrote a complete G-0004 grade into `value/evaluation/LEDGER.md`
and exited `completed` without committing. This run met it as
`error: cannot pull with rebase: You have unstaged changes` on the opening command.

Do **not** stash or discard. Check for a live sibling first (`.git/index.lock`, rebase-in-progress,
and the owning job's status in `jobs`) — if a job is still running, stop and report per the
shared-working-tree rule. If the owner has finished, the content is orphaned work: commit it
**verbatim** under its own message attributing the originating job, then proceed with your pull. It
is also a `[ops]`-class finding for the scorecard, not just a chore.

## Closing order is stage → commit → pull --rebase → push (2026-09-14)

The SKILL text reads `git pull --rebase origin master && git push origin master` as the last
commands. Taken literally that fails on your own dirty tree — you have just written the scorecard,
the backlog, the matrices and the CHANGELOG. Commit first, then rebase, then push.

## Coverage-matrix status parsing: `LIVE-with-signal` is the trap (2026-09-21)

Counting LIVE rows per sector looks like a one-line grep and is not. Three stocks rows and four
crypto rows read **`LIVE-with-signal`**, and a strict `cell == "LIVE"` test drops them silently —
this run's first parser reported crypto 5/13 and stocks 22/26 against the previous run's 8/16 and
25/28. Nothing errors; you just publish a fabricated regression.

Three rules for the parser, all learned the hard way here:

1. Match on a **word boundary**, not a prefix: `re.match(rf"^{tok}\b", up) or up.startswith(tok+"-")`.
   A bare `up.startswith(tok)` is worse than useless — my *cross-check* script used it and
   confidently reported zero unmatched rows while three rows were being dropped.
2. Order the token list so **`LIVE` is LAST**. `PIPELINE_BUILT`, `FEED_SPECCED`, `DEFERRED` and
   `DEGRADED` must all get first refusal, otherwise a status containing the substring wins early.
3. Make the parser print an **UNMATCHED list that must be empty**, and skip the header row
   explicitly (`cells[0].lower() == "indicator"`). A count with no unmatched-row assertion is an
   unverified count.

Then reconcile against the previous scorecard entry before writing. A sector count that moves by
more than the promotions you personally made this run is a parser bug until proven otherwise.

## Rank the backlog for the builder's selection rule, not for your own sense of priority (2026-09-21)

`atlas-build` takes the **topmost builder-eligible item** and a window has ~2 slots. An item parked
at slot 4 with a green probe and a READY spec is not "queued" — it is **unreachable**, and it will
stay unreachable forever while you keep writing "carried, still unpicked" in the scorecard.

Commodities proved this over **seven consecutive windows**: EIA petroleum and CFTC COT sat at slots
4–5 the whole time, and five separate scorecards blamed throughput. Throughput was never the cause;
the ordering was, and the ordering is the evaluator's own lever. If you have written "still unpicked"
about the same item twice, stop diagnosing the builder and **move it to slot 1**.

## Backlog SLOT POSITION is a confirmed actuator — and effort-tier ranking is what buries items (2026-09-28)

This is the single most useful thing the evaluator has learned about its own job,
and it was established by a controlled test, not a hunch.

**The setup.** Commodities held two items (EIA petroleum `fde3615d`, CFTC COT
`a75f8173`) that were spec-READY with green live probes since 2026-08-04. For
**seven consecutive windows** they were ranked at backlog slots 4–5 and were never
picked, while the builder shipped 2–3 items a week from slots 1–3. Four separate
runs wrote "still unpicked" and blamed builder capacity.

**The test.** The 09-21 run moved exactly those two items to slots **1 and 2** and
changed nothing else — not the builder, not the schedule, not the budget, not the
item text. **Both shipped that week** (`5aaa003` 09-22, `50894e6` 09-25) and both
promoted `built → live` on row evidence. Commodities moved 2.0 → 3.5.

**The rule that follows.** LOOP.md §4.3 says the builder takes the *topmost eligible*
item, and a two-build week never reaches slot 4. So:

- If you have written "still unpicked" about an item **twice**, stop diagnosing the
  builder. Move it to slot 1. The next run has a clean falsification: if it is *still*
  unpicked from slot 1, the defect really is in the builder's selection rule, and the
  right move then is to read `atlas-build`'s session transcript to see what it ranked
  on — not to re-rank again.
- Every starvation in the ledger is **the evaluator's fault** until it has been ranked
  at the top and still gone unpicked. "The builder didn't pick it" is not a finding
  when you put it at slot 6.

**The trap that caused it, which is subtler.** The starvation was not carelessness —
it was a *policy*: "rank M items below the S block, because throughput is uncertain."
That sounds prudent and is actively harmful. It is a proxy for throughput, throughput
was measurably ~2 builds/week for six weeks, and the proxy was permanently burying the
highest-value items in the file (the #1 filing cluster sat at slots 4–6 for six windows
because it happened to be sized M). **Retired 2026-09-28.** Rank strictly by
(money-decision impact × score delta) ÷ effort and let the ratio handle effort — do not
apply a second, categorical effort penalty on top of the one already in the denominator.

Corollary for writing the file: the rationale header should name which slot assignments
are *experiments* and state the falsification condition, so the next run can read the
result instead of re-deriving the hypothesis. Both the 09-21 and 09-28 runs did this and
it is why the result was legible at all.

## A predecessor's UNCOMMITTED run is also an unreliable NARRATOR (2026-10-12)

The 09-14 gotcha says: find orphaned output in the shared tree, check the owner is finished, commit
it verbatim. Correct, and that is what this run did (`eff94b1`, `937ac77` — the 10-05 evaluator's
whole output plus a value `[G-0009]` grade, 4 dirty files, 7 days unpublished; independently spotted
by alpha-governor `a3d771d` as *"two [files] holding 106h of unpublished scorecard"*).

But there is a second-order trap. **An uncommitted run's claims about the repo are unverified by
construction.** The 10-05 scorecard states, in its own prose, *"I re-landed the orphan's content on
master from the dev clone this run (CHANGELOG, 10-01 firm rollup, attributed)"* — and presents that
as the run's most useful act, the thing converting the deploy fix "from a judgement call into a
mechanical one". **It never happened.** That run committed nothing, so the re-landing could not
exist; `git log --all --grep='af660cda'` is empty and the runtime clone was still `1 ahead` on
orphan `84f026a` a week later, having drifted from 46 behind to **105 behind**.

So when you rescue orphaned output:

1. Commit it verbatim — it is still the best record of that week, and attribution is not yours.
2. **Then re-verify every repo-state claim it makes before carrying any of them forward.** Treat
   "I fixed X" in an uncommitted entry as a *stated intention*, never as done. The cheap test is
   whether the claim implies a commit: if it does and the run has no commits, the claim is false.
3. Say so explicitly in your own entry. The next run inherits the corrected record, not the
   optimistic one. (This run re-landed the orphan for real and said which commit did it.)

The failure mode this prevents: a backlog that keeps "mechanically unblock the deploy" at slot 1
while believing the prerequisite is already satisfied — i.e. a slot-1 item nobody can action.

## Grade the four loop schedules on JOBS, not on `last_run_at` (2026-10-12)

All four loop rows read healthy this run — unpaused, every `last_run_at` inside cadence+25 h — and
the build stage had still delivered **nothing for two consecutive slots**. `schedules.last_run_at`
is stamped when the row *fires*, not when the spawned job accomplishes anything, so a schedule
sweep alone cannot see a dark stage. (The alpha-lab governor hit the identical blind spot and
recorded it as duty-5c: read liveness as *fired AND the job reached a durable artifact*.)

For `atlas-build` the durable artifact is a commit. The honest liveness query is:

```bash
git log --since='8 days ago' --grep='^Loop-Item:' --format='%h %s'   # empty ⇒ dark, whatever the schedule says
```

Cross-check it against the job rows, and read the **shape** of those rows (duration, tokens, where
`result.summary` stops), per the 08-31 gotcha. Four green schedule rows plus an empty `Loop-Item:`
log is a `[system]` finding, not a healthy loop.

## `jobs.review_outcome` has been NULL on every build for four windows (2026-10-12)

The skill instructs you to read the build job's post-session verdict because *"atlas-build is
unattended — this weekly read is how a flagged diff surfaces"*. That mechanism is **not running**:
`aefe2fa3` (09-29), `c3fa7845` (10-02), `2d4dba59` (10-06), `bdfacc6a` (10-09) all carry
`review_outcome` NULL, and no `post_review_flagged` event exists in any of their audit logs. It last
populated on 2026-09-28.

Do not record "no blockers flagged" as a clean bill of health — it is an **absence of signal**, and
the two readings are indistinguishable from this column alone. Say "the detector is dark" and keep
the `[system]` item open. Note the plausible interaction with the dark-completion class above: a
session that dies before its final message may never reach the post-review hook at all, in which
case this column being NULL is a *symptom* of the same defect, not a separate one.

## The scanner reads the LIVE db; the pytest gate reads the TEST db — they can disagree (2026-10-19)

The standing gotchas tell you to run the glossary scanner last and to confirm `source: db` in its
header. Both were done this run and the scanner reported **`RESULT: PASS` — 0 undefined, 133 defined**.
The dashboard suite reported **`1 failed, 538 passed`**: `test_glossary_audit.py::test_zero_undefined_terms`,
undefined term `implied-volatility-expected-move`. Same term, same repo, opposite verdicts, neither tool
broken.

The scanner resolves `defined` against **`$DATABASE_URL`** (production). The pytest gate resolves it
against the auto-derived **`<db>_test`**, which is built by replaying the **migration files**. A term
seeded straight into the live DB — with no migration file — is therefore defined for the scanner and
undefined for the gate. That is exactly what had happened (next gotcha).

Consequences you must not get wrong:
- **Grade Educational depth on the GATE, not the scanner.** The gate is what `atlas_redeploy` runs, so
  it is what decides whether anything ships. A green scanner over a red gate is the evaluator certifying
  its own blindness.
- Always reconcile the two counts explicitly:
  `ls db/migrations/*.sql | wc -l` vs `psql "$DATABASE_URL" -c 'select count(*) from schema_migrations'`.
  **57 files / 58 applied** was the tell this run.
- Run the suite yourself (09-07 gotcha) — the scanner alone cannot see this class at all.

## A build that dies before pushing is NOT side-effect-free — it can leave an orphan MIGRATION (2026-10-19)

LOOP.md §5 R2 states the recovery for "atlas-build dies before push" is to *"rebuild from scratch in a
fresh clone (idempotent — **nothing external happened**)"*. **That premise is false when the item
touches the schema.** The workspace clone copies the repo `.env`, whose `DATABASE_URL` points at the
**production** database, so `dbmate up` during the build applies the migration to live *before* the
commit exists. If the session then dies at the commit step, you get:

- live DB at `0058`, repo at `0057` — schema drift with **no file to review, revert, or replay**;
- a green live-DB scanner masking a red file-derived gate (previous gotcha);
- and a `[glossary]`/`[pipeline]` defect that looks fixed from production and broken from CI.

This happened to job `22ba8777` (10-16, 1257 s, `review_outcome` LGTM, **0 commits**) whose summary
stops at *"Now the full suite and glossary scanner."* Its sibling `c863d795` shipped `44fbff0` and
even warned in its own commit body that the glossary gate was red and would block the deploy lane.

So when you grade a dark-completed build, **do not record it as a lost slot and move on**:

1. Diff migration files against `schema_migrations` — every run, it is one cheap query.
2. If an applied version has no file, that is a top-of-backlog item, and the content is recoverable
   verbatim from the live rows (here: `SELECT * FROM glossary WHERE term=…` gave the full
   `definition_md`, `formula` and `related[]` to rebuild the seed).
3. Route it as **builder-eligible S** — it is a file-creation task with a deterministic gate — and put
   it at slot 1 if it is blocking the deploy lane, because it blocks *every other item too*.

## Verify "the universe is collapsing" against a WEEKLY rollup before scoring it (2026-10-19)

The 10-12 entry's headline data-quality finding was a constituent universe *"collapsing: 520 → **399
on 10-09**, −23% and steepening"*, and it cost the dimension −0.5. Re-measuring 10-09 this run returned
**517**. Nothing was repaired in between.

`constituent_bars` **backfills**: the most recent 2–4 days are always partially fetched, so a per-day
`count(DISTINCT symbol)` read at the leading edge is a measurement of *fetch lag*, not of universe size.
Grouped by week over 60 days the series is flat — 523, 523, 523, 523, 523, 520, 521, 520, 518 — i.e.
−5 symbols in eight weeks, ordinary index turnover.

Before scoring any "X is shrinking" claim: re-measure the **same dates** the previous run cited (if
today's number for an old date differs, the metric backfills and the prior reading was an artifact),
and aggregate by week. The underlying fetch errors were real and still growing (169 × `unable to open
database file`, 199 failed downloads, 4,159 "possibly delisted") — report *those* as the defect, but do
not convert a lagging edge into a collapsing universe.

## 2026-10-29 — `x != x` cannot detect NaN in Postgres, so any always-false scan "proves" cleanliness

A build's done-evidence claimed *"live non-finite scans of candles and indicator_values are 0"* and the
run before it had used the same predicate. Both were measuring nothing:

```
SELECT 'NaN'::numeric = 'NaN'::numeric, 'NaN'::numeric != 'NaN'::numeric;  -- t | f
SELECT count(*) FROM candles WHERE open != open OR close != close;        -- 0   (always 0)
SELECT count(*) FROM candles WHERE open = 'NaN'::numeric OR close = 'NaN'::numeric;  -- 12
```

Postgres defines `NaN` as **equal to itself** and **greater than every number** so that `numeric` has a
total sort order. The IEEE-754 `x != x` idiom — correct in C, Python and float8-via-`isnan` — is
**always false** here, which means the scan would report 0 against a table of pure NaN.

Rules for this class of evidence:

- Scan with `= 'NaN'::numeric` (or `isnan(x)` for float8), never `x != x`.
- **Demand that any "the scan returns 0" claim come with proof the scan can return non-zero.** A
  detector that has never been shown to fail is not evidence. Ask the done-evidence line to include a
  deliberately-seeded fixture.
- The generalisation beyond NaN: when grading, the question is never only *what did the number say* but
  *could this instrument have produced a different number*. Two runs in a row accepted a vacuous zero.

## 2026-10-29 — a bare `[pipeline]` tag makes internal plumbing permanently unbuildable

An item tagged `[pipeline]` is caught by LOOP.md §4.3.2's solid-ground clause: pipeline items need a
`specced` `data_gaps` row **and** a spec block in the sector's `pipelines.md`. Internal work — a
freshness detector, a sync guard, a cache fix — ingests no new source, so it will **never** have either,
and the builder is obliged to skip it. From the transcript: *"Fails the solid-ground eligibility clause
(pipeline items need a specced gap + spec block). Skip, leave for the evaluator to spec/re-tag."*

Tag internal plumbing `[build:pipeline]`, `[tests]` or `[build:tooling]`. Reserve bare `[pipeline]` for
work that genuinely ingests a new external source. Three items in the 10-19 backlog carried the wrong
tag and one of them had been ranked at slot 2 for two windows while being structurally unpickable.

## 2026-10-29 — a "renders in the UI" done-evidence clause silently converts an M into an L

I wrote *"the flag renders in the UI, not only in a log"* onto a Python detector item sized **M**. On the
Atlas web surface that clause means a typed API route + a new component + a web build + `node_modules`
+ `verify-frontend` — a greenfield UI deliverable bolted onto the backend one. The builder priced it
correctly and skipped it: *"item 2 is the grander item and not safely landable in a single 30-min
window."*

**Done-evidence clauses are sizing decisions, not wishes.** Before writing one, ask which surfaces it
drags in. If a backend item wants a UI, file the UI as a separate item and let the backend land first —
otherwise the whole thing sits at the top of the queue being skipped.

## 2026-10-29 — the builder has a ~30-minute window ceiling, so ranking an M above an S buys nothing

Measured from two builder transcripts in one window: both enforced a ~30-minute ceiling, both lost
**~⅓ of it** to venv repair (workspace venv built with Python 3.9 instead of 3.12; pip 21 cannot do PEP
660 editable installs), and both then cited the remaining time as the explicit reason for skipping every
**M** item — *"eligible but M (full new pipelines) … the skill's explicit rule is to prefer the smaller
eligible item."*

So **effort is a hard gate at the builder, not a weight in the evaluator's priority formula.** Ranking
an M above an S does not get the M built; it gets the window spent on the S anyway, one slot lower. Four
spec-READY M pipelines sat at `specced` for 24–36 days this way, with live probes and spec blocks, while
the ranking was repeatedly adjusted as if ordering were the problem.

The only two levers that move M work: **slice it into S slices**, and **fix the bootstrap** so a window
is 30 minutes of work instead of 20. Put all S items above all M items and stop re-ranking.

## 2026-10-29 — `grep -c <module_name>` in a scheduler log is not proof the module ran

Three consecutive runs refused a `built → live` promotion citing *"`grep -c relative_strength` = 0
across every scheduler log"* as proof the module had never been imported. The diagnosis was right (the
scheduler PID predated the file), but the instrument was not: after a restart the module demonstrably
produced +1,176 rows and that grep **still returns 0** — it emits no log line carrying its own name.

A module's absence from the logs is evidence of its logging, not of its execution. Grade pipeline
liveness on **row counts and `max(ts)` against a same-table control cohort**, which is what actually
settled it. If you want a process-level instrument, read the scheduler's PID and start time
(`ps -o pid,lstart,etime`) against the module file's mtime — that comparison is sound and is what made
the three refusals correct despite the bad grep.

## 2026-10-29 — a per-agent GOTCHAS file cannot stop a cross-agent defect

The "a new `coverage-matrix.md` row mints a glossary slug and reds the deploy gate" lesson has been in
*this* file since 2026-08-24, after the evaluator did it twice. On 10-28 the **gap-scout** did it —
commit `40bfb89` added one row minting `sector-etf-relative-strength` — and the gate went red eight days
after the previous occurrence was cleared. The scout's charter does not carry this file.

Two takeaways for the governor:

- When the charter's "same class twice ⇒ `[system]` item" rule fires, check **which agent** tripped it.
  If the lesson lives in one agent's lesson base and another agent tripped it, the `[system]` item is not
  "re-encode the lesson" — it is **move the rule into the shared contract** (LOOP.md) or into a test
  (a pre-commit check that every new matrix row has a matching glossary slug).
- Corollary for grading: a recurrence after a documented fix is not necessarily a discipline failure. Ask
  whether the fix was ever *reachable* by the agent that failed.

## A backlog item whose work lives in ANOTHER repo is not builder-eligible at any size (2026-11-05)

On 10-29 I put `[build:tooling] fix the workspace venv bootstrap` at **slot 2** and sized it S. The
11-03 builder skipped it and said exactly why: *"a cross-repo synced-skill change with no in-session
pytest gate."* It was right, and the defect is structural, not a judgment call — the atlas builder
works in a **workspace clone of the atlas repo** and its gates are **atlas's pytest**. The bootstrap
lives in ai-server. There is no size at which that item becomes buildable by that builder; it can
only ever burn a slot.

Add this to the pre-write eligibility check, next to "does it need a `specced` gap?":

- **Does the file I am asking to be changed exist in the atlas repo?** If the fix lands in ai-server
  (skills, runner, bootstrap, deploy chain, writeback, job semantics), the item belongs in **Owner
  actions**, tagged with a note that Atlas cannot make the change. `[ops]`/`[system]` tags are the
  honest home; a `[build:*]` tag on cross-repo work is a mis-route that costs a whole window.

Note the asymmetry that makes this easy to get wrong: the *cost* is paid in atlas (every build window
pays it), so it feels like an atlas item. Where the cost lands is not where the fix lands.

## Done-evidence that requires mutating PRODUCTION data puts the item out of lane (2026-11-05)

Same window, same builder, second skip: my `[tests]` NaN item's done-evidence read *"the live counts
for `candles` and `indicator_values` both return 0 after remediation."* The builder: *"requires a
destructive production-data deletion, out of lane."* Correct — LOOP.md §6 reserves destructive
operations on populated tables to the owner, so **I wrote an item that the contract forbids its
intended executor from completing.**

The rule: **done-evidence must be producible by the builder, inside its lane, from the repo.** When a
finding has a detection half and a remediation half, they are **two items**:

- detection (scan, test, flag, instrument) → builder-eligible, S, in-repo, provable by a test;
- remediation of live rows (delete, backfill, rewrite) → **owner/ops action**, sequenced *after* the
  guard or fix is deployed so the cleanup is not immediately re-polluted.

Splitting them is also better engineering: the detector lands and starts measuring in week 1 instead
of waiting on an owner window.

## Read the builder's own skip reasons BEFORE re-ranking an item (2026-11-05)

Both of the above came from the builder's report, not from my analysis. LOOP.md §4.3.2 already says a
"no buildable items" report is *"the evaluator's input, not a failure"* — but the same applies to the
per-item skip lines in a run that **did** build something. Those lines are the single highest-value
input the governor gets, because they are the only place the loop tells you **why your own routing
failed**, in the builder's words, against the real gates.

Procedure: for every item that was offered and not taken, find the builder's sentence about it in the
job summary/audit log and quote it in the backlog re-route. Two windows running, that one habit has
turned "this item keeps getting skipped, rank it higher" (which has never worked) into a precise,
fixable defect in my own writing: bare `[pipeline]` tags, a UI clause that converted M→L, cross-repo
scope, out-of-lane done-evidence. Five instances of the class now, all found this way.

## `ON CONFLICT DO NOTHING` + a row seeded outside migrations = a permanently inert migration (2026-11-05)

Slot 1 shipped `0060` seeding `sector-etf-relative-strength` on 10-30 and the gate went green. Then
on 11-01 the monthly curator (`atlas-refresh-knowledge`, job `c872d7dc`) wrote the *same term*
directly into the live `glossary` table — 567 chars, **empty** formula, different `related` array.
Because `0060` ends `ON CONFLICT (term) DO NOTHING`, the reviewed **1,774-char** definition can now
**never** reach production, and `0060`'s `migrate:down` (`DELETE FROM glossary WHERE term = …`) would
delete the curator's row instead. The build was graded PASS and was correct; the *outcome* was zero.

Two things to check whenever you grade a seed/backfill migration:

- **Is the seed idempotent in the strong sense?** `DO NOTHING` protects the *migration*; `DO UPDATE
  SET …` protects the *content*. For reviewed, versioned prose (glossary definitions especially), the
  repo must be authoritative, so the seed must be an upsert. Require it in the done-evidence: *a test
  asserts that re-applying the seed over a pre-existing shorter row replaces it.*
- **Does any agent write that table outside migrations?** This is the `0058` orphan-migration class
  (10-19) with the roles reversed — there a builder wrote live with no file, here a curator wrote live
  ahead of a file and neutralised it. Same root: **unversioned production writes**. If the answer is
  yes, the `[system]` item is to bind that writer to the migration path, not to patch the symptom.

Grading corollary: "the migration file exists and the gate is green" is **not** evidence the content
landed. Compare `length(definition_md)` in live against the file before crediting a seed.

## The venv tax is ~2 minutes, not a third of the window — retract figures you cannot re-measure (2026-11-05)

I wrote on 10-19 and 10-29 that builders "lose ~⅓ of every 30-minute window to venv repair," built an
ordering rule on it, and put a `[build:tooling]` item at slot 2 because of it. Re-measured across two
builds: `31974097` pinned 3.12 correctly in **22 seconds**; `a92048e5` got **Python 3.9.6**, could not
import `atlas_dash`, and rebuilt — about **2 minutes**. So the class is real (three hand-repairs in
three windows) and the magnitude was inflated by an order of magnitude.

Two lessons, and the second is the important one:

- A figure quoted from a builder's *self-description of time pressure* ("a third of the window") is a
  rhetorical estimate, not a measurement. Treat it as a hypothesis and time the actual steps.
- **Retract loudly in the scorecard when you retire a number**, naming the entries that used it.
  Otherwise the inflated figure keeps propagating forward through your own prose — mine had already
  justified an ordering rule and a slot-2 assignment before anyone checked it. A governor's own
  unverified numbers are the hardest errors in this loop to detect, because every later run reads
  them as established evidence.

## `gaps-set` resets `updated_at`, which is the ONLY STUCK-BUILT clock (2026-11-17)

`gaps.set_status()` runs `set status = %s, status_reason = coalesce(%s, status_reason), updated_at =
now()`. There is no separate `built_at`, so **`updated_at` is the only measurement of how long a gap
has been STUCK-BUILT** — the number LOOP.md §3 asks you to compare against 7 days and the number
owner escalations are built on.

Consequence: **never re-stamp a `built` gap.** The tempting move — "I'll set it to `built` again with
a fresh `status_reason` recording this week's refusal evidence" — silently zeroes the clock and the
refusal history disappears with it. A gap that has been stuck 32 days reads as 0 days to your
successor, and the escalation that was finally about to bite resets to nothing.

Where the refusal evidence belongs instead: the SCORECARD entry (the `built → live` refusal table),
the coverage-matrix row note, and the owner item. All three are append-only prose; the ledger row is
the clock, and clocks are for reading.

Corollary for any other status write: a transition that *moves* the row (`specced → rejected`) is
fine, because the clock you destroy measured a state the row has left. A transition **to the same
status** is almost always a mistake.

## A red scanner over a green gate is a DEPLOY artifact — the inverse of the 10-19 trap (2026-11-17)

2026-10-19 taught: scanner green + gate red ⇒ trust the gate, because the scanner was reading a live
DB that had rows no migration file created. This run produced the mirror image and it needs its own
entry, because the same instruments disagreeing the other way means something completely different:

- `pytest -q` in `dashboard/` = **583 passed, 0 failed** (including `test_zero_undefined_terms`).
- The live scanner = `source: db` / **UNDEFINED TERMS: 2 / RESULT: FAIL**, on exactly the two terms
  the newest migration seeds.
- `select max(version) from schema_migrations` = **0058** against **61** migration files.

So the repo's knowledge is complete and *production's* is not. The one-line diagnostic: **take the
undefined terms and grep the unapplied migrations for them.** If every red term is seeded by a
migration production has not applied, the scanner is reporting a deploy defect and Educational depth
should be graded on the gate (the standing rule still holds — it is merely the generous reading this
week rather than the harsh one). If a red term is seeded by **no** migration at all, it is the
slug-minting class and a real knowledge hole.

Record **both** numbers in the scorecard either way. A bare "scanner FAIL" in a past entry is
indistinguishable between these two cases a week later, and they route to opposite places: one to a
builder slot, one to the owner's deploy item.

## A governance alarm about missing artifacts: check WHICH CLONE the alarm read, first (2026-11-19)

This run was dispatched on a hard claim — "SCORECARD.md last commit 2026-09-28 (52 days stale);
three atlas-evaluate sessions resolved `completed` with zero commits" — with instructions to diagnose
the silent-failure root cause before scoring. The claim was **false, and falsified in one command**:

```
git -C "$HOME/Library/Application Support/ai-server/projects/atlas" log -1 --format=%h   # ccf52db, 2026-10-16
git -C "$HOME/Documents/repos/atlas" log --oneline -- evaluation/SCORECARD.md | head -3  # 0cfe0bb 11-17, 0d49593 11-05, 5ef46dd 09-28
```

The runtime clone is **2 ahead / 307 behind `origin/master`** (owner item A's refused deploy), so its
newest SCORECARD commit really is `5ef46dd` 2026-09-28 — the quoted date, to the day. Two of the three
"silent" sessions had committed normally; only one died to `max_turns`.

Rules this produces:

1. **Any upstream claim about missing or stale artifacts gets its clone verified before you accept the
   premise.** The runtime clone is read-only *and* arbitrarily far behind; reading it for governance
   is a false-positive generator, and the staler the deploy item gets the louder the false alarm.
2. A dispatch that pre-commits you to an escalation ("if you cannot commit, EXIT with escalation") is
   still conditional on its premise. Check the condition — here the dev clone was clean and writable,
   so the escalation did not fire and saying so *is* the finding.
3. When you falsify the alarm, don't just drop it: the stale deploy is now corrupting the loop's own
   observability, which is a new, concrete cost to add to the owner's deploy item. A falsified alarm
   usually relocates rather than vanishes.

## Gaps filed during an outage window are artifacts — date them against the restart (2026-11-19)

Four gaps claimed whole portfolio sleeves were "entirely unpriced". The live DB said crypto 101/101
and stock 32/32 holdings priced, newest bars within a day, zero holdings >4 days stale. The
reconciliation is their filing times: **20:03–21:20 on 11-17, hours after the 14:33 restart** — they
were filed by sessions reading a cold DB mid-outage and describe a state that no longer exists.

So: before scouting a dramatic "everything is missing" gap, get `created_at` and compare it to the
nearest restart/outage window; then try to reproduce the claim against the live DB. Reject as
`outage artifact` with both halves in the reason (filing time AND the contradicting live count) —
a reason citing only the live count reads as "evaluator disagreed" to a successor.

**Do not try to date rows by `candles.created_at`.** It is a table-level default rewritten by the
upsert path: `min(created_at)` for 11-16…11-18 bars is **2026-07-09**. It cannot tell you when a row
was written, so it cannot tell you whether a sleeve was unpriced last Tuesday. Filing times plus a
live contradiction is the available instrument.

## The coverage parser must read the header-identified status column, never the joined row (2026-11-19)

A quick `re.search(STATUS, joined_cells)` parser undercounted LIVE rows by 2 and was about to produce
a phantom regression ("stocks lost a LIVE row; pm-edge lost its only LIVE row"). Cause: a LIVE
pm-edge row carries the note "DEGRADED since 2026-07-10", and with the statuses tried in priority
order `DEGRADED` matched inside the *note* before `LIVE` matched in the status cell.

Fix, and the standing shape for this instrument:

```python
hdr = [c.strip().lower() for c in rows[0].strip().strip('|').split('|')]
si  = next((i for i, h in enumerate(hdr) if 'status' in h), None)
cell = cells[si] if si < len(cells) else ''
hit  = next((s for s in STAT if re.search(r'\b' + re.escape(s), cell)), None)
```

And the validation that catches it: **run the parser against the previous run's commit and require it
to reproduce that run's published numbers** (`python /tmp/cov.py 0cfe0bb` → 61/97, exactly as
printed last week). Also assert `UNMATCHED: 0`. Any coverage delta you report is otherwise
indistinguishable from a change in your own instrument — and an instrument change dressed as a
regression sends a builder after nothing.

## yfinance error counts: one log file, always the same one (2026-11-19)

`grep -rc 'possibly delisted' volumes/logs/*.log` returned **8,320** against a prior-run figure of
5,391 — a 54% "explosion" that was pure instrument drift: `project.atlas-pm-edge.err.log` contributes
2,929 of its own, and past entries had only ever counted
`project.atlas-dash-scheduler.err.log`. Pin the file, name it in the scorecard line, and treat any
multi-file glob over `volumes/logs/` as a different series than the one you are comparing to.

## Builder-eligibility, fourth clause: done-evidence must live inside the repo (2026-11-19)

Build `e11fc21` graded PASS but **blocked slot 1** and spent the window on item 2, because the slot-1
item's done-evidence was "every Coinbase transaction type present in the live export" — owner data,
not in the repo, and the builder correctly refused to guess at money math. That is a whole slot lost
to an item that was *written* ineligible, by this skill's own predecessor.

Add to the eligibility questions you ask of every item you place in a builder slot: **can this item's
done-evidence be produced from the repo and the live DB alone?** If it needs an owner export, a
vendor account, a screenshot, or any artifact the builder cannot reach, either re-scope it to the
in-repo half (here: make the importer fail loudly on unknown transaction types, which is testable
with fixtures) or move it to the owner section — never both-at-once in one builder line.

## A COMMIT IS NOT PUBLICATION — the push is, and it is the step the 1,800 s ceiling eats (2026-11-19)

The 09-14 lesson established the closing order: stage → commit → `pull --rebase` → push. Correct, and
insufficient. Job `edb4f732` followed it exactly, committed the full weekly evaluation as `339202f` at
**01:34:09**, and was killed at **01:34:10**: `status=failed`, `terminal_reason=timeout`, **1,805 s**
against ai-server's `src/config.py:77 session_timeout_seconds = 1800`. The wall clock landed in the
one-second window **between the commit and the push**.

The result is the nastiest observable this loop produces: a complete, rigorous, correctly-committed
scorecard that **does not exist** for anybody. `origin` doesn't have it, the runtime clone doesn't
have it, and atlas-manager — reading the already-307-behind runtime clone — raised a "52 days stale,
three sessions produced no artifact" alarm whose answer was sitting in an unpushed local commit. That
alarm then cost another whole evaluation window to diagnose. Two such windows in a row were burnt on
phantoms before anyone ran `git rev-list --left-right --count origin/master...HEAD`.

So, three rules:

1. **Run `git rev-list --left-right --count origin/master...HEAD` and require `0 0` before you write
   your final message.** Not "I committed" — `0 0`. A non-zero right-hand number means this run's
   output is invisible and the run has produced nothing, whatever your transcript says.
2. **Push the SCORECARD the moment it is written**, before the backlog re-route and before the
   CHANGELOG. Two pushes in a run is free; losing the expensive artifact to the ceiling is not. The
   analysis is ~25 minutes and irreversible; the publish is ~20 seconds. Do not leave the cheap,
   load-bearing step at the far edge of the budget.
3. **Inherit this suspicion.** The 10-12 lesson says an *uncommitted* predecessor is an unreliable
   narrator. Extend it: a predecessor that says *"this entry is committed"* has told you nothing about
   whether it was **published**. Check the remote, not the reflog. `edb4f732`'s own Headline 1 declared
   the escalation condition did not fire because the entry "is committed" — true, and the run was
   nevertheless a total loss until a successor pushed it.

Do **not** fix this by editing SKILL.md yourself. The closing order lives in the lane's own executor
skill, which is a MISSION §M protected path (owner-approval-only), and `session_timeout_seconds` is
ai-server config the atlas builder cannot reach at any effort size. Record it as an **owner item**
(filed as G on 11-19) and put the lesson here, where it binds you without a contract change.

**Coda — the same invisibility class lives in the ai-server pipe too, so never `git add` this file in
production.** This file is a synced copy: the canonical is in the atlas repo, the installed copy lives
in the ai-server **production** checkout, where main commits are blocked by a pre-commit guard and doc
learnings reach `origin/runtime-learnings` via the hourly `scripts/sync-learnings.sh`. That script
collects work with `git diff --name-only -- <allowlist>`, i.e. **worktree vs index**. So if you stage
the installed copy and leave worktree == index, `git diff` returns empty, the script prints *"nothing
to publish"*, and your lesson is stranded on one disk — exactly the defect this entry is about, one
pipe over. On 11-19 the file was found `MM` (a prior session had staged it), which still publishes
because the worktree had moved on; `M ` would not have. Copy into the worktree, verify with
`bash scripts/sync-learnings.sh --dry-run` that the path is listed, and leave the index alone.

---

## 2026-12-03 — A dark host leaves no rows, so count the days, not the failures (plus three instruments that broke this run)

Four lessons from the first catch-up run that had to grade an **eight-day server-wide auth outage**
with a **three-day total blackout** inside it (jobs `2c034217` 11-23 and `c4dd2481` 11-30, the two
evaluate slots, both `Not logged in`). Each one is a thing a predecessor would have got wrong.

### 1. Grade the window by **per-day job counts**, not by failed jobs

The obvious query — "show me the failed atlas jobs in the window" — found 104 rows and told a clean
story: eight days of `terminal_reason='auth_expired'`, `status='failed'`, 0 tokens, summary
`Not logged in · Please run /login`. That story was **missing three whole days**. 2026-11-27, 11-28
and 11-29 have **zero atlas job rows of any kind**: the host was down, nothing was dispatched,
nothing failed, and *the Friday build slot is indistinguishable from a slot that was never
scheduled*. A failure leaves evidence; an absence does not. So always run the histogram:

```sql
SELECT date(created_at), count(*), count(*) FILTER (WHERE status='failed')
FROM jobs WHERE kind LIKE 'atlas%' AND created_at > now() - interval '14 days'
GROUP BY 1 ORDER BY 1;    -- missing DATES are the finding, not the failed counts
```

And do **not** trust `schedules.last_run_at` to catch this. It is re-stamped on restart: all four
loop schedules read healthy and within cadence+25h on 12-03, *after* three days of nothing. The
durable `jobs` table is this loop's only honest liveness instrument, and it is blind to dark days by
construction — which is exactly why owner item E (an **off-host** check that alarms on the *absence*
of a heartbeat) is unscoreable by this rubric and still the most expensive open defect.

### 2. The auth-death class changed shape — half of owner item B is fixed

`terminal_reason='auth_expired'` with `status='failed'` is **new** (`src/runner/result_capture.py`,
`errored_without_work`, not in `NO_ESCALATE_REASONS`). Older runs will tell you this class resolves
`status='completed'` — the 08-31 lesson (`fad40175`) — and that is no longer true. Grade it as
progress: detection works. Then check the half that does not: **zero of the six lost loop slots were
requeued**, and the loop restarted only because a human noticed. When you report a recurrence, say
which half recurred, or you will re-file a fixed defect.

### 3. **Migration count no longer measures deploy lag.** Builds migrate production.

Five scorecard entries used "N migration files in the repo vs `00NN` applied in live" as the cheap
stale-deploy proxy. This run it read **62 files / `0062` applied — a perfect match** — while the
runtime clone sat at `ccf52db` (2026-10-16), **2 ahead / 364 behind**, with ten refused deploys
behind it. Nothing deployed; the *schema* advanced anyway, because the ai-server build workspace
copies the repo's `.env` and that `DATABASE_URL` points at **production**, so `dbmate up` inside a
build run applies migrations to live (the 10-19 gotcha, previously filed as a nuisance, is actually a
write path). Net effect: production runs 48-day-old code against a schema 46 migrations ahead of it,
and **the instrument that used to reveal a dead deploy lane now reads healthy**. Use instead:

- `git -C "$ATLAS_RUNTIME" rev-list --left-right --count origin/master...HEAD` (read-only!)
- the route probe (`/swing` and `/value` are 404 in production while shipped in-repo)

### 4. `updated_at` is NOT a `specced` clock — matrix-sync re-stamps it

The 11-19 entry published two specced gaps at 47 and 55 days. The same rows now read **28.0 and 28.8
days**, because the 11-01/11-04 matrix-sync runs touched them. Report specced age from
**`created_at`**. The STUCK-BUILT clock is still `updated_at` and still sound — sync does not touch
`built` rows — so the standing rule holds: never re-stamp a `built` gap. Two different clocks, two
different rules; do not generalise one to the other.

### Bonus: the coverage-parser fix from 11-19 was insufficient

Reading only the header-identified status column is **not** enough. The pm-edge LIVE row's own status
cell contains the prose *"DEGRADED since 2026-07-10 … is retired"*, so a `\b` search inside the
correct column still scores it DEGRADED and manufactures a phantom one-row regression. Anchor the
token as a **prefix** of the cell and check `LIVE` last:

```python
hit = next((s for s in STAT if re.match(r"\*{0,2}"+re.escape(s)+r"\b", cell)), None)
```

Then the rule that should have existed from the start: **never publish a coverage delta from a parser
that has not reproduced at least two prior runs' published numbers.** This one was validated at
`0cfe0bb` → 61/97 and `339202f` → 61/98, `UNMATCHED: 0` on both, before 61/99 was reported.

---

## 2026-12-14 (twentieth run) — four lessons, two of them corrections to this file

### 1. Check the SLO against the CADENCE before calling a feed dead — `error_count 0` is the tell

`feed_status.stale_after` is **per-feed**, and `register_feed_slos()` in
`dashboard/atlas_dash/feeds.py` only registers the feeds listed in its `FEED_SLOS` dict. Everything
else silently inherits the **0025 default of 24 h**. So a feed whose *cadence is longer than its
budget* reads **STALE permanently, by construction, with `error_count` 0 the entire time**.

`edgar:financials` is the worked example and it cost two runs and one builder slot:

| reading | value | what it means |
|---|---|---|
| `last_success` | 2026-12-12 20:00 EST | its Sunday 01:00 UTC weekly cron fired **on time** |
| `error_count` | **0** | nothing is failing |
| cron | weekly (`scheduler.py:226-235`) | deliberate — EDGAR filings move on quarters |
| `FEED_SLOS` key | **absent** | 24 h budget vs 168 h cadence → STALE ~86% of every week |

12-03 called it "has died twice". 12-07 called it "recovered from its 12-day death". Neither checked
the budget. **The controls prove the mechanism**: `cftc:cot` and `eia:petroleum` are also weekly, are
registered at **200 h**, and both read FRESH at 9.8 h.

Procedure for every STALE row, before writing a word about it:

```sql
SELECT source, stale_after, error_count,
       extract(epoch FROM now()-last_success)/3600 AS hours_stale
FROM feed_status WHERE source = '<feed>';
```

then `grep -n "'<feed>'" dashboard/atlas_dash/feeds.py` and compare `stale_after` to the feed's cron
in `scheduler.py`. **`error_count 0` + stale ⇒ suspect the budget. Non-zero `error_count` ⇒ suspect
the source.** "N of 22 FRESH" is not a usable score on its own; this run's three STALE rows were three
entirely different findings (budget misconfig `error_count` 0 / dead free source `error_count` 12 /
dead feed in a blocked sector `error_count` 138).

### 2. Duplicate-check filed gaps against the WHOLE ladder, not just `filed`

The rule "duplicate → reject" is useless if the duplicate check only runs against the tier you are
draining. Prior runs compared each week's filings against `filed` only, so every week they triaged a
**fresh copy of a defect already sitting at `triaged`**. Result: the `triaged` tier reached **185 rows,
113 of them older than 60 days**, oldest 2026-08-03 — a 3.5-year queue at ~1 spec/scout-run, in which
the duplicate mass makes the top indistinguishable from the bottom.

Dump the ladder **first**, before writing any triage rule:

```sql
SELECT id, status, sector, created_at::date, title
FROM data_gaps WHERE status NOT IN ('filed','rejected') ORDER BY status, created_at;
```

Read it, then triage only what the ladder does not already carry, and **name the duplicated row id in
every rejection reason** (`'dup of a4d755bd (specced: stocks insider activity)'`). This run triaged
**1 of 337**. A low triage count is not a lazy run — deepening a queue the next stage cannot drain is
the lazy run.

### 3. When production is known to be stale, EVERY negative production probe is confounded

The 12-07 entry raised Navigability to 5.0 on the finding that "there is no `web/app/swing` and no
`web/app/value` — those were never routes". They exist and they now serve 200. They were **real routes
404ing because the runtime clone was 364 commits behind the repo that defined them.**

Checking the dev clone for a file is not a refutation of a production 404 — it is the opposite of one.
Before scoring any production symptom while the clone distance is non-trivial, establish the distance
first (`git -C "$HOME/Library/Application Support/ai-server/projects/atlas" rev-list --left-right
--count origin/master...HEAD`) and treat every negative probe as unmeasured, not as disproved.

### 4. "The gate caught it and the commit landed anyway" means the fix is not a test

C-2 (coverage-matrix rows minting glossary slugs with no seed migration) reached **occurrence N=6**
when scout commit `f64bf36b` reddened the gate for two days. Three prior entries hoped that writing
the rule more clearly in a GOTCHAS file would make it bind. It did not, and the diagnosis was wrong
anyway: `test_gate_catches_an_undefined_matrix_term` **already exists and already fired** — the agent
pushed over a red gate. When grading a recurring defect, always separate *detection* from
*prevention*: if the detector fired and the commit landed, the missing artifact is a check that runs
**before the commit lands** (pre-commit hook), and the backlog line must say so or the builder ships
a second redundant test. A detector that fires and does not stop the push is not verification, and
should be scored as such.
