# atlas-redeploy CHANGELOG

## 2026-12-04 — deploy 9b29824..fa98705 (momentum §2a gate fix + range accumulation since 2026-10-16)

- Range base from marker (9b29824); AFTER fa98705 — covers all commits accumulated since the §2a red-gate incident
- Key commit: fix(momentum): §2a criteria gate accepts `### Criteria observables` heading — E-0057 red since 2026-10-16
- Gates: dashboard 594 passed ✅; pmedge 67 passed/5 deselected ✅; momentum 563 passed ✅; trader 166 passed/9 skipped ✅; advisors 41 passed ✅; alpha-lab 32 passed/1 warning ✅; quant 77 passed/1 skipped ✅
- Web build: skipped (no web/ changes in range)
- Dep installs: skipped (no pyproject.toml or package-lock.json changes)
- Services restarted: all three (atlas pid 53386, atlas-dash-scheduler pid 53388, atlas-pm-edge pid 53392) → all RUNNING ✅
- Healthcheck: / → 200 ✅
- Marker advanced to fa987057

## 2026-09-20 — deploy ad3ee7b..f91b519 (quant weekly sweep R-0009..R-0012 + swing C-0003 close-out)

- Range: 4 commits — research(quant): weekly sweep R-0009..R-0012 (4/4 REJECT, sma_gate first DSR crossing); research(swing): C-0003 close-out INDETERMINATE; chore(advisors): 2026-09-19 digest; docs(swing): trade run blocked gotcha
- Gates: dashboard 472 passed, pmedge 67 passed, quant 72 passed/1 skipped, swing 72 passed — all green
- Web build: skipped (no web/ changes in range)
- Services restarted: none (no web/dashboard/pmedge changes); all 3 services confirmed RUNNING, healthcheck 200
- Marker advanced to f91b519

## 2026-09-17 — deploy 5e8d3b0..16966f8 (quant adversarial-audit remediation + R-0005..R-0008)

- Range: 2 commits — fix(quant): adversarial-audit remediation (real fills check, turnover/cost-drag, live sizing config, redeploy dispatch step, cadence/tripwire fixes); research(quant): weekly sweep R-0005..R-0008 (4/4 REJECT, health clean, D-0001 filed)
- No migrations
- Gates: dashboard pytest 233 passed ✅; pmedge pytest 45 passed ✅; quant pytest 72 passed, 1 skipped ✅ (triggered by quant/ path change); web build SKIPPED (no web/ changes)
- Services restarted: atlas-dash-scheduler (pid 91925) → RUNNING ✅; atlas + atlas-pm-edge already running
- Healthcheck: / → 200 ✅
- Marker advanced: 16966f88c31f821cdacb6e609fc85a0b2cb72471

## 2026-09-01 — deploy 3fdb696..ce82c14 (firm vertical)

- Range: 11 commits — feat(firm): full vertical scaffold (migration 0049, books/risk/rollup/liveness/cli, advisory-ceiling guard, CIO+risk-officer charters, atlas-cio+atlas-firm-rollup loop skills); feat(web): /firm consolidated risk-book page + Nav link; tradingcore.marks graduated from advisors; knowledge role-archetype handbooks
- Migration 0049_firm.sql: applied ✅
- Gates: dashboard pytest 448 passed ✅; pmedge pytest 45 passed ✅; tradingcore pytest 37 passed ✅; swing pytest 72 passed ✅ (tradingcore reinstalled per GOTCHAS); value pytest 46 passed ✅ (tradingcore reinstalled); firm pytest 28 passed ✅ (new gate, venv self-healed with python3.12); web build ✅ (grep '^web/' hit 3 files — Nav.tsx, firm/page.tsx, firm-queries.ts)
- Services restarted: all three (atlas pid 90820, atlas-dash-scheduler pid 90822, atlas-pm-edge pid 90826) → all RUNNING ✅
- Healthcheck: / → 200 ✅
- Marker advanced: ce82c146...

## 2026-09-01 — deploy 2482986..3fdb696

- Range: 5 commits — feat(web): earnings tables → hover tooltips + ChartDrawings.tsx (drawing tools on price charts); research(value): C-0001 TTM EBIT measured, NOT ADOPTED; data(momentum): retention drift point 2026-09-01 (data-only JSON); docs: CHANGELOG + knowledge monthly refresh (inert)
- Migration 0048_glossary_drawing_terms.sql: applied ✅
- Gates: dashboard pytest 448 passed ✅; pmedge pytest 67 passed ✅; momentum pytest 447 passed ✅ (data-only change, expected green); web build ✅ (grep '^web/' hit 7 files → npm run build ran); trader gate SKIPPED (no trader/ changes); advisors gate SKIPPED (no advisors/ changes)
- ⚠️ MANIFEST DRIFT (not a blocker): manifest.yml declares a `value` gate (value/,tradingcore/) NOT implemented in SKILL.md — value/value/fundamentals.py + value/tests/test_ttm_ebit.py shipped without executor running them. Filed as follow-up: add value/swing/tradingcore gate blocks to SKILL.md mirroring momentum/trader/advisors pattern.
- Services restarted: all three (atlas pid 59363, atlas-dash-scheduler pid 59365, atlas-pm-edge pid 59370) → all RUNNING ✅
- Healthcheck: / → 200 ✅
- Marker advanced: 3fdb69607770085fced684e60608c17a6b8417e4

## 2026-08-28 — deploy 69be6b2..97bde6b

- Range: 5 commits — feat(trader): autonomous PAPER trading vertical (executor, risk, portfolio, signals, alpaca, ledgerlink, http); research T-0003 fixtures; test(dashboard) full-chain conftest hard-fail; docs/plans/knowledge (inert); trader test suite
- Migration 0042_trader.sql: applied (new trader tables)
- Gates: dashboard pytest 444 passed ✅ (env sourced with CREW_TEST_DATABASE_URL); pmedge pytest 67 passed ✅; trader pytest 76 passed + 5 skipped ✅ (first-time venv created); momentum gate SKIPPED (no momentum/ changes); web build SKIPPED (grep '^web/' → no matches)
- Services restarted: all three (atlas, atlas-dash-scheduler, atlas-pm-edge) → all RUNNING
- Healthcheck: / → 200 ✅
- Marker advanced to 97bde6b
- Note: trader vertical ships runtime code but has no launchd service — continuous paper trading is separate work

## 2026-08-24 — deploy ef6477d..69be6b2

- Range: 11 commits — retirement vertical (k401 schema migration 0041, /retirement page + upload API, Fidelity positions-CSV parser, k401 packet + k401_review report kind, scheduler drain hook, Nav link, knowledge base + policy + 3 charters, evaluation updates, CLI weekly-review support); plus hardening tip (skip negative-quantity rows)
- Migration 0041_k401: applied (additive — new tables + fund enum + glossary seeds)
- Gates: dashboard pytest 221 passed / 223 skipped ✅; pmedge pytest 45 passed ✅; momentum gate skipped (no momentum/ changes); npm run build ✅ (/retirement compiled)
- Services restarted: atlas (web) + atlas-dash-scheduler; pm-edge unchanged and RUNNING
- Healthchecks: / → 200, /retirement → 200 ✅
- Marker advanced to 69be6b2

## 2026-08-23 — deploy faae8a5..ef6477d

- Range: 1 commit (fix(stocks): canonical fiscal-period keys — EDGAR filed period-ends absorb yfinance calendar labels)
- Migrations: none (dbmate up — no-op)
- dashboard pytest: 215 passed, 193 skipped ✅ (new test_financials.py cases included)
- pmedge pytest: 45 passed, 22 skipped ✅
- momentum gate: skipped (no momentum/ changes)
- web build: skipped — grep '^web/' returned empty (no web/ changes in range)
- Restarted: atlas-dash-scheduler (dashboard/ changed); atlas + atlas-pm-edge already running
- Healthcheck: curl http://localhost:8791/ → 200 ✅
- Marker advanced: deployed-sha-atlas → ef6477dae7c666752bd049503c7a050bda4cd59b ✅

## 2026-08-22 — deploy cbec74e..075b63a

- Range: 3 commits (feat(market): intraday 15m candles; chore(skills): atlas-evaluate max_turns bump; docs(stocks): EDGAR UA gotcha)
- Migration 0040_intraday_candles.sql applied ✅ (CHECK now includes '15m')
- dashboard pytest: 212 passed, 190 skipped ✅ (new test_intraday.py included)
- pmedge pytest: 45 passed, 22 skipped ✅
- momentum gate: skipped (no momentum/ changes)
- web build: completed successfully ✅ (AssetChart 1D/5D/1Y switcher, candles API updates)
- Services restarted: atlas (pid 22021), atlas-dash-scheduler (pid 22023), atlas-pm-edge (pid 22026)
- Scheduler started with poll_minutes=15, 3 new jobs registered (poll-15m-stocks, poll-15m-crypto, prune-intraday)
- healthcheck: 200 ✅
- Marker advanced: 075b63a

## 2026-08-22 — deploy 122b4b2..cbec74e

- Range: 2 commits (feat(stocks): EDGAR earnings backfill + levels chart; chore(skills): momo-research updates)
- dashboard pytest: 210 passed, 188 skipped ✅
- pmedge pytest: 45 passed, 22 skipped ✅
- momentum gate: skipped (no momentum/ changes)
- web build: completed successfully ✅ (EarningsHistoryChart.tsx + portfolio assetId page)
- Services restarted: atlas (Next.js), atlas-dash-scheduler (new edgar-backfill weekly job)
- atlas-pm-edge: untouched, RUNNING ✅
- healthcheck: 200 ✅
- Marker advanced: cbec74e
