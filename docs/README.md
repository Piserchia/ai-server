---
id: guide-docs-readme
type: guide
status: living
date: 2026-04-17
supersedes: []
superseded_by: null
summary: >-
  Reading guide for the docs/ set: a table of every major document with its
  purpose and when to read it, plus recommended reading orders for debugging
  and for improvement work.
---

# docs/

Reading guide for this documentation set. Start here if you're a Claude Code
session picking up work on this repo, or a human returning after a break.

## What's in here

| Doc | Purpose | When to read |
|---|---|---|
| [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) | Failure-mode-first debugging guide | **Always** when something's broken |
| [`LIBRARY.md`](LIBRARY.md) | **Generated** index of every design document (specs, plans, reports, charters, guides, research) with its `id`, `status` and supersession links; regenerate with `python scripts/lib.py index`, query with `python scripts/lib.py status <id>` / `show <id> --section <n>` / `grep <term>` | Before citing or building on any spec or plan — check it is current |
| [`AUDIT_2026-07-12.md`](AUDIT_2026-07-12.md) | Full-system audit vs the four mission directives + P0–P4 remediation (implemented same day — see its status table) | Understanding why isolation/plan/evaluate exist |
| [`EVALUATION_2026-08-30.md`](EVALUATION_2026-08-30.md) | **Latest** full-system audit (third-party "grokbot" holistic evaluation) + 2026-08-31 remediation disposition | Understanding current gaps + what was fixed/deferred |
| [`EVALUATION_2026-07-28.md`](EVALUATION_2026-07-28.md) | Historical full-system gap audit (deploy/UI/testing/lifecycle/docs) — remediation tracker, superseded 2026-08-30 | Historical context |
| [`SDK_MIGRATION_2026-07-27.md`](SDK_MIGRATION_2026-07-27.md) | SDK-native overhaul: container lane removal, guard hooks, subagents, structured outputs, review-bug fix | Understanding the current execution/isolation model |
| [`CONTAINERS.md`](CONTAINERS.md) | **HISTORICAL** — the retired docker lane (removed 2026-07-27) | Only for archaeology; see SDK_MIGRATION_2026-07-27.md for what replaced it |
| [`EVALUATION_2026-04-18.md`](EVALUATION_2026-04-18.md) | Architecture evaluation (April 2026) | Planning improvement work |
| [`EVALUATION_2026-07-10.md`](EVALUATION_2026-07-10.md) | Runtime audit: loop defects, cleanup, subagent suite + task table (July 2026) | Before any reliability/cleanup work |
| [`EVALUATION_2026-07-10-atlas.md`](EVALUATION_2026-07-10-atlas.md) | Atlas deep-dive: doc verdicts, contract check, ops (July 2026) | Working on atlas |
| [`superpowers/plans/2026-07-10-eval-remediation.md`](superpowers/plans/2026-07-10-eval-remediation.md) | Executable remediation plan T1–T17 (July 2026) | Executing planned work |
| [`superpowers/plans/`](superpowers/plans/) | All executable task-by-task implementation plans | Executing planned work |
| [`superpowers/plans/2026-08-10-model-router.md`](superpowers/plans/2026-08-10-model-router.md) | APPROVED 2026-08-17, never started — dynamic multi-provider model router (Codex/Gemini/OpenRouter/local lanes, per-provider failover, INV-21 containment). **Superseded in scope by the 2026-09-25 multi-model platform spec** (its R0–R5 become phases P3–P5 there, with amendments) | Historical context for the multi-model spec |
| [`superpowers/specs/2026-10-08-pickem-charts-design.md`](superpowers/specs/2026-10-08-pickem-charts-design.md) | **PROPOSED** — pickem "ask for a chart": per-player natural-language charts built by a `pickem-chart` skill (Opus 5 / low) with a tool-less `pickem-chart-check` subagent, stored as sandboxed SQL + chart spec and re-run live on every view; capability-key ownership, rate caps, six owner decisions (§15) | Before touching the pickem chart lane |
| [`superpowers/plans/2026-10-08-pickem-charts.md`](superpowers/plans/2026-10-08-pickem-charts.md) | Implementation plan for the spec above (11 tasks across the pickem and ai-server repos, ordered rollout) | Executing the chart feature |
| [`superpowers/specs/2026-10-05-observability-and-trading-unblock-design.md`](superpowers/specs/2026-10-05-observability-and-trading-unblock-design.md) | **PROPOSED — the project of record.** Observability, control and the trading unblock: one grammar + control plane, a durable notify outbox with cards that move, approvals as buttons, a runner-checked Deliverable Contract, lanes + per-family weekly budgets + the cost/quota ledger, the two trading tokens and a trading-health page, and ≈ −$19/month all-in of measured spend cuts (≈ −$27 of belts less the forced Haiku→Sonnet price change). Anthropic-only, four phases with kill switches (**only Phase 1 is planned**), eight owner decisions; §14 lists everything deferred with its reopening trigger | Before any observability, control-plane, effectiveness, trading-unblock or spend work; owner review pending |
| [`superpowers/specs/2026-09-25-multi-model-platform-design.md`](superpowers/specs/2026-09-25-multi-model-platform-design.md) | **SUPERSEDED IN SCOPE 2026-10-05** by `superpowers/specs/2026-10-05-observability-and-trading-unblock-design.md` — multi-model platform design: control plane + Deliverable Contract + cross-vendor grading + provider registry/quota + executor seam; phases P0–P6; **26 owner decisions (D0–D25)** + a §12a owner runbook; produced from the 2026-09 LLM landscape research + a 6-design judge panel + three applied adversarial review rounds (log at the end of the spec). The owner took its **D0** branch "keep the money rules", so its cross-vendor machinery is **deferred, not planned** — **partly reopened 2026-10-21** by `superpowers/plans/2026-10-21-cross-vendor-writer-slice.md` (Codex executor, dispatch, per-provider quota; see that row) | The reference for the vendor-research synthesis, the review rounds and the full design of every item the cut spec's §14 defers (it cites these §-numbers) |
| [`superpowers/plans/2026-10-21-cross-vendor-writer-slice.md`](superpowers/plans/2026-10-21-cross-vendor-writer-slice.md) | **BUILT 2026-10-21 (branch `multi-model/cross-vendor-writer`; merge + deploy are the owner's call)** — the cross-vendor writer slice: Codex (`codex exec --json`, ChatGPT Free login) as the first non-Anthropic executor; `[provider/]model_id` registry (`models.yml`), migration 007, dispatch at the single executor call site, a pre-push Anthropic review gate on every non-Anthropic diff (no switch can disable it), per-provider quota keys, provider on every surface; fail-closed behind `ROUTER_PROVIDERS_ENABLED=anthropic`. §1 aggregates done/planned/in-progress, §7 is the owner runbook, T8 is the owner-merged protected-path bundle, T10 the live canary | Before touching the Codex lane, enabling a second provider, or scheduling a routine on a non-Anthropic model |
| [`superpowers/plans/2026-10-21-observability-phase1-recut.md`](superpowers/plans/2026-10-21-observability-phase1-recut.md) | **IN PROGRESS — owner "go" for Tier A 2026-10-21 (branch `observability/phase-1`; A1–A7 landed: migration 008 + origin, quota-reset label, `src/notify/` outbox, runner writes + bot delivers, launchd alerters via `python -m src.notify send`; B1–B4 landed: `pricing.py` as the one `cost_usd_list`, typed `ResultMessage` capture + terminal reasons, token/cost columns stamped on both lanes, `scripts/cost-reconcile.py` + the weekly timer; C1 landed: `backup.sh` atlas `-Fc` dump + sealed secrets + 60-d/35-d retention, `scripts/restore-drill.sh`, `install-launchd.sh timers-only` + timer env block + `&amp;&amp;` plist escaping, the ops-hygiene runbook below)** — Observability Phase 1 re-cut against the landed Codex slice: the 2026-09-25 P0 plan's 21 tasks re-numbered to migration **008**, de-duplicated against what the slice shipped (`terminal_reason`/`model_served`/`resolved_provider`, registry, `_terminal_values`), split into Tier A (the handoff's priority order: notify outbox + origin → cost columns + reconcile → ops hygiene → `provisioning_gap`) and Tier B (the rest of the spec's Phase-1 row); task-level, each task cites its P0 section as the design of record | Before building any Phase-1 item; the P0 plan is read through this plan's §0 deltas |
| [`HANDOFF-2026-10-28-observability-phase1.md`](HANDOFF-2026-10-28-observability-phase1.md) | **Session handoff, 2026-10-28** — verified state of Observability Phase 1 Tier A on prod (migration 008, outbox, cost stamps, provisioning pre-check, backup/drill), the two defects found and fixed (a test writing to the prod DB; `model_served` taking the CLI's own small-model call and mispricing Opus work at Haiku rates), the open owner items, and the build conventions that cost time to learn | Starting a fresh session on the server, or picking up Tier B / the trading unblock |
| [`runbooks/2026-10-21-phase1-ops-hygiene.md`](runbooks/2026-10-21-phase1-ops-hygiene.md) | **Owner runbook (C1, 2026-10-21)** — the by-hand ops steps of Observability Phase 1, in order with verification lines: §0 entry probes (`/api/jobs` → 401, `plutil` credential grep → 0), §1 `pmset autorestart`, §2 R2 bucket + `rclone` remote `r2` + the free-tier sizing rule, §3 backup seal key, §4 restore drill (first-run shape: PASS + two WARNs), §5 `install-launchd.sh timers-only` / the full install outside market hours, §6 Ollama prune (spec D5), §7 D4 confirmations, §8 bingo's PostToolUse hook via the bingo repo, §9 what to write back to the plan's §8 | Doing the owner's share of Phase 1 (plan §7); after any installer run; when `backup.log` says `offsite SKIP` / `seal SKIP` or the drill prints `WARN` |
| [`superpowers/plans/2026-09-25-multi-model-platform-p0.md`](superpowers/plans/2026-09-25-multi-model-platform-p0.md) | Implementation plan for the cut spec's **Phase 1** — re-pointed 2026-10-05 (migration 007, full ResultMessage capture + typed terminal reasons, notify outbox + persisted origin, Telegram hygiene, settings-override refusal, always-on audit redactor, provisioning-gap pre-check, credential canary, `pricing.py` + two-window cost reconcile, alembic manifest, ops hygiene runbook); 20 tasks — the `SDK_RECORD` recorder left with the cut | Executing Phase 1 of the 2026-10-05 spec |
| [`research/llm-landscape-2026-09/00-comparison-matrix.md`](research/llm-landscape-2026-09/00-comparison-matrix.md) | **LLM landscape research set (2026-09-24)** — 28 adversarially fact-checked docs: one per vendor/runtime (Claude, ChatGPT/Codex, Grok, Gemini, DeepSeek, Mistral, Meta, Perplexity, Qwen, Kimi, GLM, MiniMax, MiMo, Nemotron, Copilot, Cursor, Kiro, OpenClaw/Hermes, aggregators, local models, Cloudflare AI Gateway, search APIs, open-weight hosts, connector reachability, orchestrators) + cross-cuts (subscription-automation terms, finance/trading AI, benchmarks); the matrix reconciles them | Any vendor/model/pricing/terms question; start at the matrix |
| [`research/llm-landscape-2026-09/design-panel/`](research/llm-landscape-2026-09/design-panel/) | Design panel behind the multi-model spec: six architecture proposals (`design-*.md`), the judged synthesis (`design-synthesis.md`) and the code-level current-state map (`current-state-map.md`, constraints C1–C26) — the documents the spec cites as "state map §n" / "interface-first §n" | Verifying the spec's overhaul verdict, compliance claims and `file:line` citations |
| [`superpowers/plans/2026-08-26-autonomous-trading.md`](superpowers/plans/2026-08-26-autonomous-trading.md) | Autonomous trading vertical (atlas `trader/`): evidence-honest design — deterministic paper executor + risk kernel, 3-worker learning loop, owner-only live ignition | Before any trader-vertical work; live-money questions |
| [`PHASE_3_PLAN.md`](PHASE_3_PLAN.md) | Domain + tunnel + Caddy + bingo + market-tracker | **SHIPPED** — historical reference |
| [`PHASE_4_PLAN.md`](PHASE_4_PLAN.md) | Expansion skills + MCP servers + event triggers | **SHIPPED** — historical reference |
| [`PHASE_5_PLAN.md`](PHASE_5_PLAN.md) | Operations (upkeep, backup, server-patch, review-and-improve) | **SHIPPED** — historical reference |
| [`PHASE_6_PLAN.md`](PHASE_6_PLAN.md) | Polish (research-deep, ideas, update-poll, restore, SSE, /schedule) | **SHIPPED** — historical reference |
| [`assistant-system-design.md`](assistant-system-design.md) | Original full system design doc | Background reading; phase plans supersede it where they disagree |
| [`superpowers/specs/2026-10-21-moneymachine-company-design.md`](superpowers/specs/2026-10-21-moneymachine-company-design.md) | **BUILT 2026-10-21, armed phase 0** — MoneyMachine Company: a bucketed, self-running agent company (`etf` / `longterm` / `shortterm` / `crypto`; one shared six-officer hierarchy as nine `mm-*` skills; arbitrage-first hypothesis families; `mmcore` deterministic spine + keyless adapters; three schedule rows; weekly owner memo). Reports only — INV-22: no order path. Owner decisions D0–D8 in §16 | Before any MoneyMachine work; owner review of §16 |
| [`superpowers/plans/2026-10-21-moneymachine-company.md`](superpowers/plans/2026-10-21-moneymachine-company.md) | Implementation plan for the spec above (15 tasks across the `moneymachine` repo and ai-server: constitution, `mmcore`, adapters, four buckets, nine skills, division charter, registries, schedules, gates, provisioning) | Executing the MoneyMachine build |
| [`superpowers/specs/2026-12-02-project-desk-design.md`](superpowers/specs/2026-12-02-project-desk-design.md) | **ACCEPTED 2026-12-02** — Project Desk: the owner's dashboard (needs-you inbox, per-project boards, deliveries with what and why, chat with a project manager) plus one project-manager agent per desk, a Postgres ledger, a free once-a-minute delivery check, worker → evaluator work orders, a GPT worker lane and a Grok lane built switched off; three phases | Before building or changing anything under `src/desk/`, `desk_app/`, the `pm*` skills or migration 009 |
| [`superpowers/plans/2026-12-02-project-desk-phase1.md`](superpowers/plans/2026-12-02-project-desk-phase1.md) | **ACCEPTED 2026-12-02** — Project Desk phase 1 ("See") implementation plan: migration 009 + ledger, tick, `pm` skill and desk MCP tools, `/api/desk`, the web app |
| [`superpowers/plans/2026-12-04-project-desk-phase2.md`](superpowers/plans/2026-12-04-project-desk-phase2.md) | **ACCEPTED 2026-12-04** — Project Desk phase 2 ("Ask → delivered"): work orders, the orchestrator, `pm-worker` and `pm-evaluate`, one automatic fix round, review wakes and backoff, deploy orders under each project's rule; milestone 2 adds the GPT lane and platform kinds. |
| [`superpowers/plans/2026-12-04-project-desk-suggestions-and-live-chat.md`](superpowers/plans/2026-12-04-project-desk-suggestions-and-live-chat.md) | **ACCEPTED 2026-12-04** — Project Desk: Suggestion cards (a manager proposes work; Approve turns it into a request it carries out), a one-time re-sort of every board, then a live chat with a manager. The owner's two decisions of 2026-12-04, ahead of the GPT lane. |

## Recommended reading order for a new Claude Code session

**If you're debugging a broken installation:**

1. Read `../MISSION.md` — understand what the system is supposed to do
2. Read `TROUBLESHOOTING.md` from the top — find your symptom
3. Follow the diagnostic commands, then the fix
4. If the root cause doesn't match anything in the file, add a new entry
   following the template at the end of that doc

**If you're working on system improvements (post-phase era):**

All 6 phases are shipped. Improvements are now tracked in
`docs/EVALUATION_2026-04-18.md` (15 recommendations, 14 shipped, 1 deferred)
and `docs/EVALUATION_2026-07-10.md` (runtime audit, tasks T1–T17; executable
plan in `docs/superpowers/plans/2026-07-10-eval-remediation.md`).

1. Read `../MISSION.md` — stay oriented on objectives
2. Read `../CLAUDE.md` and `../SERVER.md` — current state of the repo
3. Read `../.context/SYSTEM.md` — module graph and invariants
4. Read `docs/EVALUATION_2026-04-18.md` — status table at top shows what's done
5. Read module-level `../.context/modules/<x>/CONTEXT.md` for modules you'll touch

**If you're an SDK session (runner-invoked):**

1. Your SKILL.md already contains your instructions — follow them
2. If your skill declares `context_files` in frontmatter, read those files first
3. Otherwise, follow the instructions in your Active Skill section
4. The server directive preamble has already been tailored to your task type

**If you're making ad-hoc improvements (not tied to a phase):**

1. Read `../MISSION.md`
2. Skim `../.context/SKILLS_REGISTRY.md` — don't duplicate existing skills
3. Skim `../.context/PROJECTS_REGISTRY.md` — know what's hosted
4. Do the work
5. Update the relevant `CHANGELOG.md` per `../.context/PROTOCOL.md`

## How each phase plan is structured

Every `PHASE_N_PLAN.md` follows the same 10-section layout:

1. **Goal** — one paragraph on what this phase delivers
2. **Done =** — the concrete, observable success criterion
3. **Status** — shipped / in-progress / not-started
4. **Decisions locked in** — things prior sessions agreed; don't re-litigate
5. **Open decisions** — things that must be resolved before / during execution
6. **Architecture refresher** — the mental model for this phase
7. **File-by-file plan** — every file to create or modify, with a sketch
8. **Runbook** — step-by-step commands with checkpoints
9. **Rollback** — how to back out if something breaks
10. **NOT in this phase** — explicit scope ceilings

If something conflicts between a phase plan and actual repo state: **trust
the repo, flag the discrepancy** as a new entry in `TROUBLESHOOTING.md`.

## Self-contained promise

Each phase plan is designed to be opened in a fresh Claude Code session with
no prior chat context. The only prerequisites for a phase plan to be
executable:

- The repo at the prior phase's commit
- The phase plan itself
- `../MISSION.md` and `../.context/SYSTEM.md` for orientation
- Standard Mac Mini environment (Postgres, Redis, claude CLI, gh CLI, etc.
  per `../GETSTARTED.md`)

If a phase plan references a file that's supposed to exist but doesn't, that
means either (a) an earlier phase wasn't fully executed — fix that first —
or (b) the plan has drift; update it before proceeding.

## Using these docs in Claude Code CLI

A typical session:

```bash
cd "$HOME/Library/Application Support/ai-server"
claude

# In Claude Code:
> Read docs/PHASE_3_PLAN.md. We're executing Phase 3. Start at step 1
> of the runbook.
```

Or for debugging a failed job:

```bash
> Read docs/TROUBLESHOOTING.md and volumes/audit_log/<job_id>.jsonl.
> The job failed with <error message>. Diagnose and propose a fix.
```

The repo's `CLAUDE.md` already primes the session with these conventions,
so you usually don't need to re-state them.

## Keeping this doc set current

- When you **ship a phase**: update the corresponding `PHASE_N_PLAN.md`'s
  "Status" line to `SHIPPED` with commit SHA. Add a brief "What actually
  happened vs the plan" section at the bottom if any deviations.
- When you **hit a new failure**: add to `TROUBLESHOOTING.md` using the
  template at its bottom.
- When you **change an architectural decision** that a future phase
  depends on: update that phase's "Decisions locked in" section.

Do not rewrite history in these docs. They're a permanent record of
intent. If a decision reversed, *add* the reversal with a date; don't
delete the original.
