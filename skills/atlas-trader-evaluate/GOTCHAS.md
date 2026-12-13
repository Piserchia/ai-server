# atlas-trader-evaluate — gotchas

Seeded 2026-08-26 at commissioning. Append mechanical lessons here; never
rewrite old entries.

- 2026-08-26: `atlas-dash` requires DATABASE_URL passed explicitly (no
  .env autoload) and runs from the dashboard venv:
  `set -a; source .env; set +a; dashboard/.venv/bin/atlas-dash ...`
  (pattern from skills/atlas-evaluate/GOTCHAS.md).
- 2026-08-30: `atlas-dash learn trader_strategist|trader_adversary` FAILS —
  `unknown expert`. The roster is the `EXPERTS` tuple in
  `dashboard/atlas_dash/knowledge.py:23-27` and the trader vertical was
  never added to it. Until that lands (LEDGER T-0005 proposal 4), record
  earned lessons verbatim in the ledger entry instead of dropping them.
- 2026-08-30: `trader.runs` has NO `started_at` column — the timestamp is
  `ts` (same for `orders` and `halts`). `equity_curve` keys on `day` (date).
  Save a round trip: `\d trader.runs` before writing the first query.
- 2026-08-30: in the `assistant` DB the columns are `schedules.name` /
  `job_kind` / `cron_expression` (NOT `kind`/`cron`) and `jobs.kind` /
  `resolved_skill` / `completed_at` (NOT `skill`/`finished_at`).
  `schedules.last_run_at` prints in local time (EDT), so a 17:30 UTC cron
  correctly shows 13:30.
- 2026-08-30: check `trader.orders` for rows stuck in a non-terminal status
  EVERY week. `open_recorded_orders` filters `status IN
  ('new','accepted','partially_filled')`, so Alpaca's `pending_new` is never
  reconciled and the row strands at `filled_qty=0`/`filled_avg_price=NULL`
  forever. Positions still reconcile (that path queries the broker, not our
  table), so runs look clean and the suite stays green — the daily report
  will NOT catch this. Query:
  `select status, count(*) from trader.orders group by 1;`
- 2026-08-30: coverage denominator = NYSE sessions AFTER
  `schedules.created_at`, not the raw calendar week. Sessions predating the
  schedule are not misses; state both numbers so the grade is honest either
  way.
- 2026-09-07: derive coverage from an INDEPENDENT NYSE session calendar, not
  from the rows that exist. A missed run leaves no row anywhere, so absence
  is invisible to every query that starts from `trader.runs`. T-0010 found a
  lost session (2026-09-04) only by listing the week's sessions first and
  diffing. Cheap confirmation that a date was a real session (read-only, no
  order path): `GET data.alpaca.markets/v2/stocks/bars?symbols=SPY&
  timeframe=1Day&adjustment=split` with the repo's `.env` creds — if a
  completed daily bar exists, the market was open.
- 2026-09-07: an IDENTICAL `schedules.last_run_at` microsecond across
  unrelated schedules is an OUTAGE signature, not a cadence — it means the
  runner restarted and drained every overdue schedule at once. Confirm the
  host with `last reboot` (a boot with NO preceding `shutdown time` = unclean
  down) and by `ls -la volumes/logs/` mtimes, which cluster at the last write
  of the old boot and the first of the new. `scripts/schedule-monitor.sh` is
  a launchd timer on the same host and detects NONE of this.
- 2026-09-07: a catch-up run is NOT a recovered run. `trader/executor.py` is
  today-only — it has no gap detection and no backfill — so the paper job
  firing late runs for *today* and leaves the missed session permanently
  absent. Never read "the schedule fired" as "the session was covered".
- 2026-09-07: the frozen benchmark pair is recorded on the WRONG convention.
  `trader/alpaca.py:148` requests `"adjustment": "split"`, so
  `equity_curve.spy_close/bil_close` are PRICE series, while CLAUDE.md rule 7
  demands SPY TOTAL RETURN (and the T-0003 harness used dividend-adjusted
  bars — different series). BIL and SGOV go ex MONTHLY on the first business
  day; SPY quarterly (Mar/Jun/Sep/Dec). Check every window for an ex-date
  before quoting the pair: a ~29bp one-day drop in BIL *and* SGOV together is
  a distribution, not a rate move. The error is one-directional and always
  flatters the book. Correct by substituting the mean of the neighbouring
  non-ex-date daily returns and SAY you did.
- 2026-09-07: `equity_curve.*_close` are 13:31 EDT PARTIAL-bar marks, not
  closes (executor runs 17:30 UTC, 2.5h before the 16:00 close; T-0008 A3).
  Book and benchmarks share the instant so relative returns are valid — but
  never call them closes and never expect them to tie to published figures.
- 2026-09-07: use the LIVE convention's backtest maxDD for PROTOCOL §4
  demotion thresholds: `v1_dailygate` **0.188521** (T-0008), NOT the
  `v1_monthend` control 0.307268 that T-0005 used. The executor runs the
  daily gate, so the correct thresholds are ~39% tighter.
- 2026-09-13: run `select status, count(*) from trader.runs where ts >= ...
  group by 1` EVERY week and treat `stale_data` as a failure, not a row.
  Coverage ("did a row appear?") and productive coverage ("did the executor
  finish its path?") are different numbers — T-0013 was 4/4 = 100% on the
  first and 1/4 = 25% on the second. Always report both.
- 2026-09-13: `stale_data` returns at executor step 5, BEFORE the kernel
  (step 7) and the equity/benchmark snapshot (step 9). So a stale session
  writes NO `equity_curve` row and NEVER evaluates `daily_loss_halt_pct` or
  `max_drawdown_kill_pct` — the book sits unguarded. Step 4 still honours
  *standing* halts; it is detection of a NEW breach that disappears. Never
  read `stale_data` as "a safe no-op".
- 2026-09-13: the usual cause of `stale_data` is `missing: ["SGOV"]`, and it
  is structural, not market conditions. `settings.yaml` uses
  `data_feed: iex` + `stale_quote_halt_minutes: 10`, and SGOV has near-zero
  IEX market share — it had ZERO IEX prints in the 17:00–17:35Z band on 2 of
  4 sessions in T-0013's week while SPY printed ~900. Confirm per session
  with `GET data.alpaca.markets/v2/stocks/trades?symbols=SGOV&
  start=<day>T17:00:00Z&end=<day>T17:35:00Z&feed=iex` and compare the last
  print time against the 17:30Z run.
- 2026-09-13: `ledgerlink.prior_close_equity` returns the last
  `equity_curve` row that EXISTS, not the previous session. Every hole in the
  curve silently widens the "daily" loss breaker's window (T-0013: 09-10's
  check measured a 5-session move against a 1-day limit). When grading, always
  recompute the true day-over-day equity path yourself before accepting
  "0 breaker trips" — the trip counter is produced by a mechanism that may
  have run on a minority of sessions.
- 2026-09-13: T-0002 observable (a) admits `stale_data` as a SATISFYING
  status, so it scores 100% in a week the executor worked once in four.
  Score it as written anyway (PROTOCOL §1 — never re-read a sealed clause to
  reach a preferred outcome, in either direction) and record the gap as a
  card-design finding + proposal. Sealed cards are never amended; a successor
  card is the only route.
- 2026-09-13: cheap ex-dividend check for the benchmark pair — pull the same
  bars twice, `adjustment=all` and `adjustment=split`, over the window. If
  the two series are identical, no distribution went ex and F5 has zero
  magnitude that week; if they differ, the split series understates total
  return. Faster and more reliable than eyeballing for a ~29bp drop.
- 2026-09-13: the skill's GOTCHAS/SKILL live in TWO places — the prod
  checkout `skills/atlas-trader-evaluate/` (where sessions write) and the
  atlas repo `integrations/ai-server/skills/atlas-trader-evaluate/` (the
  staged copy). They drift: T-0010's six appends never reached the atlas copy
  and were re-synced in T-0013. `diff` them at the start of every grade and
  re-sync as part of the ledger commit.
- 2026-09-20: the SGOV freshness clock is the last **ROUND-LOT** print, not
  the last print. `/v2/stocks/trades/latest` (what `alpaca.get_latest_trades`
  calls) honours the consolidated-tape convention and excludes odd lots
  (condition `I`), so T-0013's "count IEX prints in the 17:00–17:31Z band"
  method OVERSTATES freshness and mispredicts: 09-18 had a print 8m10s before
  the run (inside the 10-min limit → predicts `ok`) but the row is
  `stale_data`, because that print was 4 shares and the last qualifying print
  was 34m old. Always filter `"I" not in t["c"]` before computing staleness.
  With the filter, all five sessions of T-0017's week resolve exactly.
- 2026-09-20: the paper account credits **no distributions at all**. `GET
  paper-api.alpaca.markets/v2/account/activities` (unfiltered) returned 20
  lifetime rows — 18 `FILL`, 1 `FEE`, 1 `JNLC`, **zero `DIV`** — while two
  ex-dates passed with the positions held (SGOV 09-01 $0.305×99, SPY 09-18
  $1.89×117 = $251.33 = 25bp of opening equity, never received). So
  `equity_curve.equity` is a PRICE-return series too. Check the activity feed
  before quoting any total-return comparison; `cash` sitting unchanged for
  weeks is the cheap tell.
- 2026-09-20: **correction to the 2026-09-07 F5 entry** — the benchmark
  price-vs-total-return error is NOT one-directional. Because the book itself
  receives no distributions (see above), the error flatters the book against
  **SPY** (both sides understated; the book, at ~89.5% SPY, slightly less) and
  **penalises** it against **BIL** (book understated ~22bp, BIL unaffected
  when no bill-fund ex-date falls in the window). T-0017: +10.2bp/−85.2bp on
  the price convention vs +7.6bp/−63.1bp corrected. Always state which
  convention the grade used.
- 2026-09-20: `trader.orders` rows stuck at `pending_new` are NOT missing
  data — the fills are at the broker. `GET /v2/account/activities?
  activity_types=FILL` reconciles 1:1 to `broker_order_id` with qty and price
  (T-0017: all 10 rows fully filled, SPY vwap 765.6799). Before carrying
  observable (c) as "unscorable" another week, check the broker; the
  distinction between "no data" and "unreconciled data" is the whole finding.
- 2026-09-20: a week can arrive where **neither** benchmark endpoint exists in
  `equity_curve` (T-0017: both 09-11 and 09-18 were `stale_data`). Reconstruct
  from the last IEX print before 17:31Z and VALIDATE the method on the days
  the record does contain — T-0017 reproduced `bil_close` exactly and
  `spy_close` to 0.3–1.6bp on 09-14/09-15, and reproduced T-0013's
  independently-derived 09-11 SPY mark to the cent. Say in the entry that the
  pair was rebuilt; a grade that must rebuild the mandated pair is a failing
  result on its own terms.
- 2026-09-20: BIL is thin on IEX too — **zero** prints in the 17:00–17:31Z
  band on 09-18 and 7 all session. Widen the tape query to the full day when
  pulling a BIL mark, and state the mark's age (09-18's was 1h39m stale, ≤1bp
  of distortion on an instrument that moves ~1bp/day, but say it).
- 2026-09-27: `schedules.last_run_at` is stamped when the runner **ENQUEUES**,
  not when the job finishes — so a schedule whose job was enqueued and then
  stranded prints a perfect cadence. T-0022's 09-25 paper job shows
  `last_run_at` on time while `trader.runs` has no row for the session. Build
  liveness on terminal job **status**, and add this to the weekly sweep:
  `psql assistant -c "select id,kind,status,created_at,error_message from jobs
  where status in ('queued','running') and created_at < now() - interval '3
  hours' order by created_at;"` — a `queued` row older than a few hours is a
  lost session, and nothing else in the stack reports it.
- 2026-09-27: the quota-requeue path has a publish-before-commit race.
  `src/runner/main.py:449` LPUSHes the job id to the queue HEAD *before*
  `:450-455` commits the row back to `queued`; a consumer winning that window
  reads `running` and returns at `:332-333` with **no log line and no audit
  event**. Signature: status `queued`, `error_message = "queued for quota reset
  (…)"`, `started_at` still the FIRST claim, last audit event
  `job_requeued_for_quota`. Corroborate from `volumes/logs/runner.out.log`: if a
  job RPUSHed to the TAIL after the stranding starts the instant the pause
  expires, the head entry was already consumed. Eliminate the alternatives
  cheaply — `redis-cli info server` uptime (a restart loses the list),
  `/clear` sets `cancelled` not `queued`, last `runner starting` line predating
  the stranding rules out a restart, and `reconcile.requeue_stranded_queued()`
  is **startup-only** and writes a `REQUEUE_EVENT` when it fires.
- 2026-09-27: `scripts/schedule-monitor.sh` — the watchdog installed after the
  08-17 governor-dark incident — has failed **every** scheduled run since
  2026-09-02 (`pipenv: command not found`, rc=127: `pipenv` lives at
  `~/.local/share/virtualenvs/ai-server-*/bin/pipenv`, not on the PATH line 12
  exports). Line 25 (`(( rc != 0 )) && exit 0  # not a finding`) then exits
  before the DM block, so a dead collector is indistinguishable from an
  all-clear — including the unconditional Sunday one. NEVER read the absence of
  a schedule-monitor alert as health; `tail volumes/logs/schedule-monitor.log`
  and check for `rc=0` before crediting it.
- 2026-09-27: ex-date ≠ pay-date. T-0017 asserted $251.33 of distributions
  "silently foregone" from ex-dates alone; only SGOV's $30.20 (ex 09-01, pay
  ≈09-03) was actually overdue — SPY's $221.13 (ex 09-18) pays ≈09-30. An 8×
  overstatement. Before calling a credit missing, confirm the **pay** date has
  passed, then check `GET paper-api.alpaca.markets/v2/account/activities`.
- 2026-09-27: Alpaca trade timestamps carry a VARIABLE fractional-second width
  (5 to 9 digits seen in one week), so both `fromisoformat` and a fixed-width
  regex fail. Zero-pad and truncate to exactly 6:
  `h,f=s.rstrip("Z").split("."); datetime.fromisoformat(h+"."+(f+"000000")[:6])`.
- 2026-09-27: the round-lot staleness method (F10) is now **9/9 over two
  weeks** — it predicted all 4 of T-0022's `ok`/`stale_data` outcomes exactly.
  Treat it as the settled way to explain a `stale_data` row before opening any
  new hypothesis.
- 2026-09-27: in the `assistant` DB the schedule on/off column is `paused`
  (boolean, default false) — there is NO `enabled` column. `\d schedules`
  first; add it to the list of name drifts already recorded for 2026-08-30.
- 2026-10-04: the tape endpoint silently breaks the round-lot staleness method
  on liquid symbols. `/v2/stocks/trades` returns **ascending** and truncates at
  `limit`, so a wide intraday window (13:30Z → run time) hands you a page whose
  LAST element is mid-session, not the last print. T-0027 read SPY as STALE by
  97.5/67.3/120.6 min on three sessions that were `ok` — all three pages were
  exactly 10000 rows. Tell: `len(trades) >= limit`. Fix: query a NARROW window
  (40 min before the run resolved all 5 sessions exactly) or follow
  `next_page_token`. Never trust the last element of a capped page.
- 2026-10-04: BIL and SGOV go ex on the FIRST BUSINESS DAY of the month —
  together. 2026-10-01 took BIL $0.265 and SGOV $0.305 on the same day, which
  hits the benchmark (BIL) and the book (SGOV holding) simultaneously and in
  OPPOSITE directions for the comparison. A raw-price weekly read showed BIL at
  **−20.74bp** (a T-bill fund cannot lose 21bp/wk — that IS the tell) and
  flattered the book by +32.79bp against it. Always run the
  `adjustment=all` vs `adjustment=split` diff before quoting the pair.
- 2026-10-04: when the dev clone is dirty (LOOP.md R1) the grade does NOT have
  to be lost. `git clone` origin/master to `/tmp`, author the ledger entry
  there, commit and push from that clone, and leave the shared clone untouched
  — no stash, no reset, no clean, nothing forced. Declare the deviation in the
  ledger entry so it is auditable. Losing a week's durable grade is the worse
  failure; mutating another loop's state is the forbidden one.
- 2026-10-04: to recover a decoy round's answer-key plaintext (the governor must
  publish it, and it is delivered "out-of-band" i.e. NOT in the repo), grep the
  research job's audit log on the host:
  `grep -o 'bb06cce5' volumes/audit_log/<research_job_id>.jsonl` then read
  ~1500 chars of context — the key's construction is captured verbatim in the
  `tool_use` input. ALWAYS re-hash the reconstructed plaintext and compare to
  the committed digest before publishing; a mismatch voids the round and is
  itself the finding. Corollary worth reporting every time: this means the
  "out-of-band" channel is host-local cleartext co-located with the artifacts,
  which PROTOCOL §6 forbids (T-0027 F19).
- 2026-10-04: `trader.runs.equity` is populated even on `stale_data` rows while
  `equity_curve` is NOT — so the true day-over-day equity path is always
  recoverable from `runs` when the curve has holes. Use it to re-derive the
  daily-loss breaker independently (the F12 `prior_close_equity` widening makes
  the system's own check untrustworthy). T-0027: curve 4/5 but runs 5/5.
- 2026-10-04: a zero-order rebalance day can be arithmetically CORRECT —
  reproduce `diff_to_intents` before calling it a dead code path. On a $100k
  book at 90/10, SPY's rounding gap is routinely < one $765 share (`qty=0`) and
  SGOV's < `min_order_notional` $50, so the monthly rebalance legitimately
  emits nothing. Related standing fact: `cash` has been exactly $450.10 in
  every `equity_curve` row since inception because the floor sleeve gets a flat
  10% weight and there is NO residual-cash sweep, despite the YAML comment
  claiming the floor "receives all idle/residual cash" (T-0027 F20).
- 2026-10-04: check `jobs` for OLD stranded rows every week, not just the
  graded window — T-0022's two F14 casualties were still sitting in `queued`
  ten days later and nothing in the stack reaps or alerts on them. A fixed
  finding and an unreaped one look identical unless you re-query by status
  rather than by date.
- 2026-10-11: `ledgerlink.high_water_equity()` is `SELECT max(equity) FROM
  trader.equity_curve` (`ledgerlink.py:144-146`) and `upsert_equity` only runs
  at executor step 9 — AFTER the `stale_data` return at step 5. So every stale
  session's equity is permanently excluded from the drawdown kill-switch's
  reference point, and the error is **fail-open** (understated peak →
  understated drawdown → less likely to halt). T-0031: the true all-time high
  101606.11 was set 2026-10-06 on a `stale_data` session; the system still
  believed 100808.11 (09-03), understated 78.5bp, with 14/30 lifetime marks
  invisible. ALWAYS compute lifetime high-water and maxDD from `runs.equity`
  (complete) and report the delta against `max(equity_curve.equity)` (the
  sample the system actually uses) — the delta IS the finding. Generalise: when
  two tables record the same quantity, the one written EARLIER in the code path
  is ground truth and the later one is a sample; never take an extremum from
  the sample.
- 2026-10-11: the staleness guard protects `needed = set(pos_map) | {"SPY",
  "SGOV"}` (`executor.py:243`), so **BIL — a benchmark, never a position — has
  NO freshness guard at all**. `bil_close` comes from step 9's bar, not from
  `prices`, so the mandated benchmark leg can be marked from tape of unbounded
  age and nothing flags it (T-0031: BIL's last round-lot print was 54.2 min
  before the 10-06 run, 16.9 min before 10-08). Never assume the pair has a
  freshness contract; state each mark's age when it matters.
- 2026-10-11: the `adjustment=all` vs `split` ex-date screen can come back
  EMPTY, and that is a result worth stating explicitly, not a skipped step.
  When the two series are byte-identical across the window, price convention
  and total-return convention COINCIDE on the benchmarks AND on the book, so
  the grade's numbers are exact rather than corrected — say so. The monthly
  BIL/SGOV ex is the FIRST business day, so any window starting after ~the 2nd
  of a month typically screens clean (T-0031: 10-05→10-09 clean because the
  ex was 10-01).
- 2026-10-11: cross-check any rebuilt SPY mark against
  `runs.details.positions.SPY.market_value / qty` — the executor records the
  broker's position mark on EVERY row including `stale_data` ones. T-0031:
  90583.74/117 = 774.22 vs the tape rebuild 774.205 on 10-05, and the method
  reproduced the one recorded `bil_close` exactly / `spy_close` to 0.9bp. Two
  independent sources for a mark the curve never stored.
- 2026-10-11: terminating a stranded job is queue hygiene, NOT recovery. Both
  of T-0022/T-0027's F14 casualties went terminal on 2026-10-05 (`37adacc9`
  `failed`, `8f415798` `cancelled`) and the fleet-wide sweep is clean — but the
  executor is today-only with no backfill, so 09-25's session is permanently
  absent from `trader.runs`. Report "casualties cleared" and "race fixed" and
  "session recovered" as three separate claims; they are not the same claim.
- 2026-10-11: `scripts/schedule-monitor.sh` is ALIVE again — `rc=0` on every
  run from 2026-10-05 onward after 33 days of `rc=127`. Keep checking for
  `rc=0` anyway: line 25's `(( rc != 0 )) && exit 0  # not a finding` was NOT
  fixed, so the next collector failure will again be indistinguishable from an
  all-clear. A revived watchdog is not a trustworthy watchdog.
- 2026-10-11: do not read one good coverage week as repair. Productive coverage
  ran 100/100/25/40/25/**80**/20 across seven weeks with ZERO interventions on
  the cause; T-0027 read the 80% as the start of a fix and the next week printed
  the worst figure in the vertical's life. Before crediting an improved metric,
  name the change that produced it — if there is none, it moved exogenously and
  will move back.
- 2026-10-18: `schedules.last_run_at` showing a FLAWLESS cadence is not evidence
  the loop ran — it stamps at ENQUEUE (F13). T-0032: all three trader schedules
  showed perfect weekly/daily stamps across a 71h29m window in which the runner
  started ZERO jobs fleet-wide. This is the complement of the identical-
  microsecond outage signature: that one looks broken and is, this one looks
  perfect and is dead. ALWAYS build liveness on terminal job **status** +
  `completed_at`, and cross-check `started_at - created_at` lag per job.
- 2026-10-18: a fleet-wide queue pause is invisible in the `assistant` DB — the
  jobs just sit `queued`. The only durable record is
  `volumes/logs/runner.out.log`: `grep -n "quota queue pause set\|quota pause
  expired" ` and pull the window with `grep -oE "window=[a-z_]+"`. T-0032:
  `window=seven_day`, `reset_at=2026-10-16T00:00:00+00:00`, 71h29m30s of dead
  queue. The five_hour window recovers on its own inside a session; the
  seven_day window does not, and it is the one that eats whole weeks.
- 2026-10-18: cheapest way to SEE a multi-day stall before theorising about it:
  `select date_trunc('hour',started_at) h, count(*) from jobs where started_at
  > now() - interval '14 days' group by 1 order by 1;` — the gap is visually
  unmissable and it dates both edges. Then attribute the exhaustion with
  `select kind, count(*) ... group by 1 order by 2 desc` over the 7 days BEFORE
  the pause edge. T-0032: 231 starts, `atlas-report` 42 (≈44 fanned out by one
  sweep in 90s), the whole trader vertical 6 = **2.6%**. The order path is a
  minority tenant of a shared quota it does not itself consume.
- 2026-10-18: `executor.py` derives `today` from the BROKER CLOCK at step 1
  (`broker_now.date()`), then returns `market_closed` if `is_open` is false. So
  a job drained from a backlog days late writes a **factually false**
  `market_closed` row dated the day it finally ran — and T-0002 observable (a)
  ("a run row exists") ACCEPTS it. Count rows by STATUS and reconcile against
  the NYSE calendar yourself; never let row-existence stand in for execution.
  A single day can also end up with multiple contradictory rows (10-16: one
  `ok` + three `market_closed`).
- 2026-10-18: `trader.equity_curve` has no instant/timestamp column — only
  `day`. A backlog-drained or early run therefore mixes sampling instants into
  one series with nothing marking it. T-0032: the week's single productive run
  landed 15:02:19Z, 2h29m before the mandated 17:31Z convention, and 76.7bp of
  move sat inside that one row. ALWAYS rebuild the 17:31Z mark from the tape
  for every session in the window rather than trusting stored rows — and state
  the stored-row answer too, because the delta is the finding (10-08→10-16 as
  stored read −3.34bp vs the rebuild's −153.02bp: every number correct,
  understated by ~150bp).
- 2026-10-18: while positions are static you can reconstruct book equity
  exactly from the tape — T-0032: `117*SPY + 99*SGOV + 450.10`, validated to
  +0.17bp against the one recorded row at its actual instant. Use it. But note
  the weight-attribution residual is then TAUTOLOGICAL (you rebuilt equity from
  the same weights you are attributing to); say so in the ledger instead of
  presenting it as independent confirmation.
- 2026-10-18: detection working is not recovery existing. `schedule-monitor.sh`
  ran `rc=0` daily through the whole outage and DM'd the owner `STUCK
  atlas-trader-paper` on three consecutive days. Nothing acted. When the
  watchdog fired correctly and the loop still died, lead the grade with THAT —
  it is a different and worse finding than governor-dark, because the
  observability spend is already paid and bought nothing.
- 2026-11-01: a **whole-host outage** is invisible to every in-box watchdog AND
  self-heals the metric they watch. Signature (T-0040, 4d 4h 9m): a multi-day
  `started_at` gap in `jobs`; a MATCHING gap in `volumes/logs/healthcheck.log`
  (the 5-minute launchd timer did not run either — this is what distinguishes a
  host outage from a runner crash or a quota pause); no `runner starting` line
  in `runner.out.log` across the gap; and `last reboot` showing a boot with NO
  preceding `shutdown time`. Afterwards `schedules.last_run_at` and
  `schedule-monitor.sh` both read HEALTHY, because the recovery drain re-stamps
  every schedule before the watchdog next runs. `schedule-monitor.sh` has no
  retrospective gap detection at all. So: diff the week's sessions against an
  independent bar list AND check `healthcheck.log` for a gap — never conclude
  availability from anything the host says about itself after the fact.
- 2026-11-01: **`status='completed'` is not evidence a job did anything.** When
  the bundled Claude CLI is logged out, the session returns one text line —
  `Not logged in · Please run /login` — in 2–13s and the runner writes
  `status='completed'` with `terminal_reason='error'`, `model_served=NULL` and
  zero tokens. T-0040: 24 jobs inside 70 seconds of the recovery drain,
  including that week's governor grade (`dad97337`, 8.1s, no ledger entry, no
  DB read). This SUPERSEDES T-0032's "build liveness on terminal job status".
  The honest predicate, add it to the weekly sweep:
  `select kind,count(*) from jobs where status='completed' and
  terminal_reason='error' and model_served is null and created_at > now() -
  interval '14 days' group by 1;`
- 2026-11-01: grepping `volumes/audit_log/*.jsonl` for an error STRING yields
  false positives, because meta-jobs (`self-diagnose`, `*-manager`,
  `alpha-governor`, and the governor's own session) read logs and the string
  lands in their own `tool_result`. T-0040: 38 files matched "Not logged in",
  only **24** were genuine failures — and one of the false positives was the
  grading job itself. Always confirm a grep census against
  `jobs.terminal_reason` + `model_served` + `input_tokens` before quoting a
  count.
- 2026-11-01: never credit a control from its presence in the repo. The
  credential canary (`src/runner/credential_canary.py` +
  `scripts/credential-canary.sh`, the control designed for the bullet above) is
  **not installed**: no `com.assistant.credential-canary.plist` in
  `~/Library/LaunchAgents/`, no such label in `launchctl list`, no
  `volumes/logs/credential-canary.log`, and `volumes/telemetry/` holds only
  `schedule_adherence.json`. `com.assistant.cost-reconcile` is also absent.
  Check `launchctl list` + the log file's existence, not the module graph.
- 2026-11-01: PROTOCOL §4 rule 3's convention is **settled in the ledger as 60
  NYSE SESSIONS** (T-0005 → T-0032; T-0027/T-0031 reported the naive sign as
  auxiliary only, never as the rule firing). Count sessions from an independent
  daily-bar list, not from rows that exist. Cheap, unimpeachable sign test: the
  sign of a Sharpe ratio is the sign of the mean return, so if the trailing
  window's CUMULATIVE return is negative the Sharpe is negative under every
  annualisation, gap-handling and risk-free convention — report it that way and
  no methodology has to be defended. T-0040: 47/60 sessions, sign **−0.769**,
  rule matures ≈2026-11-18, and firing it demotes `paper → validated` which
  STOPS the executor (`active_strategies` requires `stage: paper`). Give the
  owner the date in advance.
- 2026-11-01: run the `adjustment=all` vs `split` ex screen for **every window
  you quote**, not just the grading week. T-0040's grading window (10-19 →
  10-30) was byte-identical on all three symbols, but the 60-day Sharpe window
  (08-31 → 10-30) spans two first-business-days: BIL reads **+5.46 bp** on
  price and **+64.20 bp** on total return — a 12× difference on the risk-free
  leg. Any window crossing a month boundary needs its own screen.
- 2026-11-01: the **stored-vs-rebuild delta is itself the instant-hygiene
  metric.** T-0032's stored answer was ~150 bp off because one run was drained
  from a backlog onto a 15:02Z instant; T-0040's was off by **2.58 bp (vs SPY)
  / 1.27 bp (vs BIL)** because all 8 runs fired 13:30–13:31 EDT = 17:30–17:31Z.
  `equity_curve` still has no instant column, so compute the delta every week
  and read it as the answer to "were the rows sampled where the convention
  says?" — a small delta earns the right to quote stored numbers, a large one
  means the rebuild IS the grade.
- 2026-11-17: the FIRST breaker trip in the vertical's life (T-0046 F33) was
  wrong twice, and the forensic recipe generalises: when `trader.halts` gains a
  `daily_loss` row, ALWAYS compare the halt's quoted % against the true
  single-session move recomputed from `runs.equity`. The 11-06 halt quoted
  −3.32%, which is exactly 11-04 → 11-06 (two sessions) because
  `prior_close_equity` returns the last `equity_curve` row that EXISTS and 11-05
  was `stale_data`; the true 11-06 move was **−1.50 bp**. Meanwhile the REAL
  breach, −330.06 bp on 11-05 against a −300 bp limit, was never evaluated at
  all because `stale_data` returns at executor step 5 and `check_breakers` runs
  at step 7. A halt firing is NOT evidence the breach it names happened that
  day, and no halt firing is NOT evidence no breach occurred.
- 2026-11-17: `breaker_tripped` is a status that reached step 7 AND step 9 (it
  has `kernel_rejected`, `new_halts` and an `equity_curve` row), so count it as
  PRODUCTIVE coverage — but it is **not** in T-0002 observable (a)'s allowlist
  `{ok, market_closed, stale_data}`, so it scores as a MISS there. A sealed
  clause can be made stricter by a status it never anticipated; score it as
  written in that direction too and file the gap as a successor-card finding.
- 2026-11-17: **the paper account now credits SGOV distributions** — this
  supersedes the 2026-09-20 "credits no distributions at all" entry in part.
  `/v2/account/activities` returned a `DIV` row for the first time
  (`2026-11-05 DIV SGOV 32.53 @ 0.328581, Rec Date 2026-11-02`); the 09-01 and
  10-01 ex-dates were still never credited. The cheap DB tell is `cash` moving
  off its lifetime constant **450.10 → 482.63**. So the book's equity series has
  a CONVENTION BREAK at 2026-11-05: price-return before, price-return-plus-
  credits after. Check the activity feed every week; never assume either answer.
- 2026-11-17: the unclean-down test ("a boot with no preceding `shutdown time`",
  2026-09-07 / 2026-11-01) is **NON-DISCRIMINATING on this host** — `last
  shutdown` returns ZERO records lifetime (`wtmp begins Thu Jan 22`), so every
  boot looks unclean. The decisive host-outage test is the `volumes/logs/
  healthcheck.log` GAP (the 5-minute launchd timer cannot run while the box is
  down). Use `sysctl -n kern.boottime` for the exact boot instant, and note that
  `last reboot` showed TWO boots 32 min apart on 2026-11-17 (13:09, 13:41) — a
  boot that did not stick is itself a diagnostic worth reporting to the owner.
- 2026-11-17: F32's "did nothing, recorded as success" class has a SECOND cause.
  Right after a boot the network stack may not be up: four drained jobs logged
  **10 `api_retry` events** then `text: "API Error: Unable to connect to API
  (ConnectionRefused)"` and still wrote `status='completed'`,
  `terminal_reason='error'`, `model_served=NULL`, 0 tokens — 190 s of nothing.
  The T-0040 no-op predicate catches it, but note the ORDERING: jobs enqueued in
  the same second as `runner starting` can die on a cold network while jobs that
  start 15 min later succeed. Always check `api_retry` counts in the audit
  stream before attributing a no-op to dead auth.
- 2026-11-17: the credential-canary timer IS now installed (T-0040 P0 was acted
  on — plist in `~/Library/LaunchAgents/`, label in `launchctl list`, one
  `rc=0 ok` line). Credit the install, but do not credit it with coverage it
  cannot provide: it is another host-local 06:50 timer, so it cannot run during
  a host outage, and it did not run on the recovery day either because the box
  booted at 13:41, after its window. One `rc=0` line is its entire history.
- 2026-11-17: `stale_data` can push the MONTHLY REBALANCE late, and the DB hides
  it. November's first session was 11-02 but `rebalance_due=True` appears on
  11-04, because 11-02/11-03 returned at step 5 before the rebalance logic.
  `strategy_state.last_rebalance_month` stores the MONTH, not the session, so
  the lateness is invisible unless you read `details->>'mode'` on every row.
- 2026-11-17: once the vertical passes ~55 sessions, COUNT SESSIONS OF LIFE from
  an independent daily-bar list every single week. PROTOCOL §4 rule 3 matures at
  60 NYSE sessions = 2026-11-18, while grades run Sundays — so a mandated
  demotion can mature BETWEEN grades and sit unfired for days, or not fire at
  all if the governor is dark (it was dark 3 of its last 5 Sundays). Do not fire
  it early either: 59 is not 60 (PROTOCOL §1 binds in both directions). State
  the maturity date, the sign, and the gap, and file the conjunction as an owner
  decision.
- 2026-11-22: a `daily_loss` halt BLOCKS THE DE-RISK IT EXISTS TO ENABLE, and the
  design knows it. `risk.validate` computes `halt_kinds = active | check_breakers(...)`
  (`risk.py:85-86`) and then blanket-rejects every intent on line 90-91 — so a
  breaker that trips at step 7 blocks that same step's intents, and the kernel is
  NOT side-aware (a sell-to-cash is rejected exactly like a buy). `risk.py:92`
  already exempts `daily_loss` when `mode == "flatten"` ("to move the book to the
  cash floor", line 12) — but `executor.py:225` sets `flatten = HALT_KILL_SWITCH in
  halts`, so flatten is reachable ONLY from the kill-switch and a gate-driven
  risk_off rotation runs `mode="normal"` and dies. T-0054: the first gate flip in
  the vertical's life (11-20, risk_on→risk_off) emitted 19 intents (sell 116 of 117
  SPY in 9 chunks, buy 819 SGOV) and ALL 19 were rejected `"halt active:
  ['daily_loss']"`. Whenever you see `gate_flipped=True` on a `breaker_tripped`
  row, the crash truncation that is strategy_v1's ONLY advertised compensation was
  withheld on the one day it was called for — lead with it.
- 2026-11-22: **PROTOCOL §4's demotion lever is INERT in v1 code — do not mistake
  the DB write for compliance.** `trader.strategy_state.stage` is write-through
  only: its sole reference in the order path is `executor.py:424`, which reads the
  stage and writes it straight back (`st.get("stage") or "paper"`). Nothing
  consults it. The executor's trading set is `config/settings.yaml:23
  active_strategies` via `executor.py:69-72`, then `executor.py:402` hardcodes
  `cfg = self.strategies["strategy_v1"]`. So demoting in the DB changes NOTHING
  about Monday's run. And both config routes are traps: editing
  `strategy_v1.yaml`'s `stage:` while it stays in `active_strategies` turns
  `tests/test_adoption_gate.py::test_active_strategies_exist_and_are_paper_stage`
  RED, and emptying `active_strategies` makes line 402 raise `KeyError` MID-RUN
  (after the run row, health check and broker reconciliation already executed).
  Fire the mandated DB demotion anyway, then report the inertness as the finding
  and escalate — never quietly treat the write as enforcement.
- 2026-11-22: a demotion can COLLIDE with a pending de-risk, on a deadline. After
  a halt fires, `clear_recoverable_halts` clears `daily_loss` where `ts::date <
  today`, so the NEXT session's run clears it at step 4 and proceeds; and
  `diff_to_intents` trades any symbol past the drift band even when
  `is_rebalance_day=False` (SPY at 88.7% against a 0% risk_off target = ~88.7pt
  drift vs a 5pt band). So the blocked rotation re-fires automatically one session
  later with NO action from anyone. When you demote in the same grade, say which
  way inaction resolves and give the owner the UTC deadline — the governor's
  mandated act and the executor's queued act can point in opposite directions.
- 2026-11-22: a supervisory LLM session can re-enter the ONLY order path twice in
  one job. T-0054 job `122a33ce` ran `python -m trader.executor` at 17:30:54Z and
  AGAIN at 17:31:29Z, the second time piped into an inline `python -c` just to
  pretty-print `kernel_rejected` — and that second pass wrote the
  `halted_standing` row. Tell: run-row count > paper-job count for a date (6 rows
  / 5 sessions). It was harmless only because the halt the first pass created
  blocked the second at step 4; had the first been `ok`, the full submit path
  re-ran 35s later with only idempotent `client_order_id`s in the way. ALWAYS
  reconcile `count(trader.runs)` per date against `count(jobs)` per date, and read
  the audit JSONL's Bash `input.command` values rather than trusting one row per
  job.
- 2026-11-22: the 17:31Z sample instant is FAIL-OPEN inside the breaker too. On a
  down-trending day the breaker sees less loss than the session delivered: 11-20
  was −301 bp at 17:31Z and **−323.36 bp close-to-close**, so a session breaching
  only after 17:31Z is invisible to `check_breakers` entirely. Cheap exact
  validation of any close-convention rebuild: `GET paper-api.alpaca.markets/v2/
  account` returns `equity`/`last_equity` as of the last close — T-0054's
  `117*SPY + 99*SGOV + 482.63` reproduced the broker's 91153.76 **to the cent**.
  Use the broker as the third witness, not just the stored rows.
- 2026-11-22: F33's halt-forensics check can come back CLEAN, and that is a
  reportable pass, not a skipped step. T-0054's 11-20 halt quoted −3.01% and the
  true 11-19→11-20 single-session move from `runs.equity` was −3.014% — correct
  for the first time in the vertical's life, because BOTH endpoints were genuinely
  consecutive sessions each holding an `equity_curve` row, so `prior_close_equity`
  did not widen. Also run the complement every week (no-halt ≠ no-breach): T-0054's
  only step-5 return, 11-18, moved +0.45% then −0.97% — nowhere near the limit, so
  nothing went unevaluated. Compute both; report both.
- 2026-11-22: PROTOCOL §4 rule 2 ("two daily-breaker trips in 10 sessions") needs
  the trips counted on the independent SESSION list, not on dates. T-0054's trips
  (11-06, 11-20) are **11 sessions apart** — no 10-session window holds both, so
  the rule misses by exactly ONE session. Report the spacing explicitly when it is
  near, because one more trip inside ten fires it. Related: rule 2's remedy is
  "back to paper", which is a NO-OP when the strategy is already at paper — say so
  rather than implying a rule fired.
- 2026-11-22: T-0002's kill criterion is "(a) < 80% over 4 CONSECUTIVE weeks", and
  a week at EXACTLY 80% breaks the run (80 is not < 80). T-0054's series was
  10-19 60%, 10-26 100%, 11-02 **80%**, 11-09 0%, 11-16 60% ⇒ consecutive count
  **2**, not 4. Compute the whole series and the run length every week; do not
  fire early (PROTOCOL §1 binds in both directions) and do not lose track of how
  close it is. Note its remedy (demote to `validated`) converges on §4 rule 3's.
- 2026-11-22: the §6 no-lessons baseline deadline (2026-11-26) arrived still
  un-runnable: `trader_strategist`/`trader_adversary` are STILL missing from
  `dashboard/atlas_dash/knowledge.py:23-27` (unfixed since 2026-08-30, ~12 weeks).
  With no injected lessons there is no treatment arm. The governor's duty-6 move is
  to FILE the instruction to record it MISSED-BY-CONSTRUCTION with the roster line
  cited as cause — do NOT let the research cycle burn budget fabricating a baseline,
  and do not run it yourself. Check how many research cycles (Wed 13:00 UTC) fall
  before the deadline and say so.
- 2026-11-22: the two skill copies (prod `skills/atlas-trader-evaluate/` and atlas
  `integrations/ai-server/skills/atlas-trader-evaluate/`) were found IN SYNC for
  the second week running — `diff` is now cheap and usually clean, so keep running
  it, but the real discipline is re-syncing the atlas copy in the SAME commit as
  the ledger entry right after you append here, before the push.
- 2026-12-06: a gate computed from a daily bar FETCHED INTRADAY is computed from an
  UNFINISHED bar. `signals.py:51` takes `closes[-1][1]` as `price`, and the executor
  fetches at 17:30Z — 2.5h before the NYSE close — so the "month-end close" driving
  the SMA gate is whatever the tape happened to print at 17:30. T-0060's whole
  round trip (sell 116 SPY 12-01, re-buy 104 SPY 12-03) came from 12-03's 17:30:48Z
  round-lot print 739.74 clearing the upper band 739.4745 by **+3.59 bp**; the
  OFFICIAL close 728.16 was 11.31 points INSIDE the band, i.e. on the close
  convention the gate never flips risk_on anywhere in the window. ALWAYS reproduce
  a recorded `gate_flipped=True` against the official closes before accepting it as
  signal — and note that this defeats the config's only named whipsaw control: a
  ±1% hysteresis band damps nothing when the sample feeding it is noise.
- 2026-12-06: when you reproduce a gate and your arithmetic disagrees with the
  recorded run row, do NOT assume your arithmetic is wrong — that disagreement IS
  the finding. T-0060's headline (F39) exists only because the close-convention
  computation said HOLD-prior while `runs.details` said `risk_on gate_flipped=True`.
  Resolve such a conflict by finding the mechanism (which input did the code
  actually read, and when), then verify the code's input from two independent
  sources (tape round-lot print 739.74 and the broker position mark 739.63 agreed).
- 2026-12-06: `_reconcile`'s drift excuse (`executor.py:_drift_explained`) nets
  closed orders over a FIXED `now() − 7 days` lookback against a snapshot that is
  one session old, so it double-counts any fill already reflected in the snapshot.
  T-0060's first-ever `reconcile_break` is a pure FALSE POSITIVE: the 7-day net is
  −116 + 104 = −12 ⇒ 1 − 12 = −11 ≠ 105, while netting only orders submitted AFTER
  the snapshot instant reproduces 1 + 104 = **105** and 195 − 98 = **97** to the
  share. General rule: a snapshot-vs-live comparison needs a netting window that
  STARTS AT THE SNAPSHOT, never a fixed lookback. Two faults compounded here — all
  30 orders were stranded in `pending_new`, which `open_recorded_orders` cannot see
  (it filters `status IN ('new','accepted','partially_filled')`), so the cheap
  excuse path was unavailable too.
- 2026-12-06: a latent data defect becomes load-bearing the first time the system
  does the thing it was never exercised on. The `pending_new` gap sat harmless for
  months of no-trade sessions and only mattered the week a full rotation ran. When
  grading a week with a FIRST (first flip, first rotation, first break), expect the
  novelty to have surfaced a dormant bug, and go looking for it.
- 2026-12-06: `max_orders_per_run: 10` is a ROTATION constraint, not a throttle. A
  full SPY→SGOV allocation change needed 19 intents; 10 were accepted and 9 SGOV
  buys were rejected "max orders per run reached", and because `risk.py` simulates
  SELLS FIRST the liquidation always completes while re-investment starves. The
  book landed at **79.01% raw cash** instead of the SGOV floor, forgoing $24.28
  (~2.5 bp) of yield — and that single mechanism fully explains T-0002 observable
  (b)'s 79.78-point miss. Before trusting any per-run cap, COUNT the intents a
  complete allocation change requires.
- 2026-12-06: a defect that makes money is still a defect. T-0060's realised
  whipsaw cost $129.62 (13.39 bp), but had T-0054's F34 not blocked the 11-20
  de-risk the same artifact would have cost **−$4,491.21 (−492 bp)** — so the
  defects SAVED ~4.9% this window. Quantify the counterfactual and label the gain
  **luck**, in the ledger, in those words, so no later session reads the headline
  +4.78% as vindication of the gate.
- 2026-12-06: the credential canary DETECTS but does not ACTUATE. On 11-23/24/25/26
  it fired rc=2 + ALERT, the first at 11:50:04Z — **37 minutes before** that day's
  paper run — and eight days of dead vertical followed anyway. An alert with no
  actuator buys nothing; lead the grade with the latency between first detection
  and first human/automated response, not with the detection itself.
- 2026-12-06: `jobs.terminal_reason='auth_expired'` is the new honest failure signal
  (the 2026-11-30 change writes `failed`/`auth_expired` instead of the old
  silent-success no-op), and T-0040's predicate now returns ZERO hits in 18 days —
  that class is FIXED. But `auth_expired` ∈ `NO_ESCALATE_REASONS`, so the record
  became honest and the alarm vanished in the same change: 104 jobs died quietly
  fleet-wide. This SUPERSEDES part of the 2026-11-01 silent-success entry — keep
  checking the no-op predicate (cheap, proves the fix holds) but build liveness on
  `status`+`completed_at`+`terminal_reason` counts, and treat a cluster of
  non-escalating terminal reasons as a finding in its own right.
- 2026-12-06: T-0002's kill criterion FIRED (first time). Record how the counter
  resolved so no future session has to re-derive it: observable (a) ran 11-09 0%,
  11-16 60%, 11-23 0%, 11-30 60% = **4 consecutive weeks < 80%**, exactly as
  T-0054 projected one week earlier. Second independent leg: observable (b) missed
  by 40×. The leg that did NOT fire was the kernel one — no limit was breached, and
  the execution plumbing (observable (c)) PASSED for the first time ever (slippage
  −0.00/+1.00/+0.50/−1.32 bp against a 40 bp bar across 48 fills). When the card
  says "an incident entry sealed", seal it as its own ledger id (T-0061) rather
  than folding it into the GRADE entry — and state the mechanical effect honestly:
  NONE, because T-0054's F35 (stage is write-through only; the executor hardcodes
  `strategy_v1`) is still unremediated, so a demotion does not stop trading.
- 2026-12-13: `feed=iex` or 403. `GET data.alpaca.markets/v2/stocks/bars` without
  an explicit `feed` defaults to SIP and the free tier refuses it
  (`HTTP Error 403`). `trader/alpaca.py:get_daily_bars` passes
  `{"feed": "iex", "adjustment": "split"}` — copy BOTH into any evidence script,
  or the benchmark pull dies before the grade starts. Related psql trap from the
  same session: `order by equity desc limit 1` returns the WRONG high-water
  because NULL sorts first in Postgres DESC — always `where equity is not null`.
- 2026-12-13: an early return suppresses the SIGNAL, not just the measurement.
  T-0063 F47: the gate owed `risk_off` on 2026-12-07 under BOTH conventions
  (close 721.09, 17:31Z 720.22, lower band 724.8315), but a halt (step 4) on
  12-07 and `stale_data` (step 5) on 12-08/12-09 returned before step 6, so
  `strategy_state.gate_state` kept reading `risk_on` until 12-10 and NOTHING
  recorded that a flip was due. Cost: 105 × (720.22 − 709.07) = **$1,170.75 =
  123.5 bp** (17:31Z) / 105 × (721.09 − 705.35) = **$1,652.70 = 174.2 bp**
  (close). Therefore: reproduce the gate on EVERY session of the window from the
  tape, not only on the sessions whose `runs.details` recorded a flip. A week
  with three consecutive early returns is a week with an unrecorded signal.
- 2026-12-13: a FALSE-POSITIVE breaker is strictly worse than a missing one — it
  fails to measure the risk it names AND blocks the de-risk that would reduce it.
  T-0063 F48: the 12-10 `daily_loss` halt quoted −3.31%, which is the 12-03 →
  12-10 FIVE-session move (96822.10 → 93619.25), because `prior_close_equity`
  reads the last EXISTING `equity_curve` row (F12 widening); the true
  single-session move was **−1.552%** (`runs.equity`) / −2.329% (close-to-close),
  both inside the −3.0% limit. It then rejected all 18 rotation intents (F34's
  second occurrence). AUDIT A HALT'S ARITHMETIC BEFORE GRADING ITS EFFECT, and
  never read a trip count as information — two of three lifetime trips were wrong.
- 2026-12-13: "stale" and "absent" are different failures. A late mark can be
  aged and bounded; a leg with ZERO qualifying round-lot prints before the run
  instant cannot be marked at all. T-0063 F54: BIL had no round-lot print before
  the 12-09 run (first qualifying print 81 minutes AFTER it), and F46 means no
  freshness guard covers the benchmark leg anyway. Check the empty case before
  reporting an age — `rl[-1]` on an empty list is the bug that hides this.
- 2026-12-13: a timeout is not a retry. T-0063 F52: the 12-09 research cycle hit
  exactly 60 min, and the escalation spawned `self-diagnose` — a DIAGNOSIS, not a
  re-run — so the cycle is permanently lost (`trials.jsonl` silent since
  2026-10-21). Read what the escalation actually SPAWNED (`jobs.resolved_skill`
  of the child), not merely that one occurred.
- 2026-12-13: two limits can be individually sound and jointly impossible. Prove
  it closed-form: `max_order_notional_pct: 10` forces ~10 chunks per leg, so a
  two-leg rotation needs ~19–20 intents against `max_orders_per_run: 10`. T-0063
  F49: 8 SGOV buys rejected "max orders per run reached" (650 sh, $65,357.50)
  because `risk.py` simulates sells first, leaving the book at 0.75% SPY /
  30.18% SGOV / **69.07% cash** — a 69.82-point miss vs the 100%-SGOV target.
  This is the SECOND consecutive week the same pair of caps starved a rotation;
  multiply the caps out before trusting either.
- 2026-12-13: compute the static-weight expectation BEFORE crediting a signal
  with a benchmark beat. T-0063: the book beat SPY by +59.50 bp (−234.13 vs
  −293.63) in a down week, but at opening weights 80.01% SPY / 10.17% SGOV /
  9.82% cash the beta-explained return is **−234.13 bp** — residual **+0.00 bp**.
  The entire "beat" is the cash sleeve; the gate's only genuine contribution was
  the 12-11 rotation's 2.5 hours out of SPY, 104 × (709.07 − 705.35) = **$386.88
  = 41.3 bp**. Also state the tautology risk whenever the book equity was
  rebuilt from the same marks as the benchmark. And the pair still rules: the
  book lagged BIL by −242.33 bp, so beating SPY is not a pass.
