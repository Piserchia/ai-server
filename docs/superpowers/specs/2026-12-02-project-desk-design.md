---
id: spec-2026-12-02-project-desk
type: spec
status: accepted
date: 2026-12-02
supersedes: []
superseded_by: null
summary: >-
  The Project Desk: a web app at the dashboard hostname where the owner sees,
  per project, what is being worked on, what is blocked, what shipped and why,
  and the short list of things only they can unblock; plus one project-manager
  agent per hosted project that takes requests in chat, breaks them into
  worker jobs graded by a separate evaluator, records deliveries, learns from
  misses and can be fired. A free once-a-minute check asks of every open
  request "delivered? if not, why?" and wakes a model only when something
  changed or is stuck. Claude runs the managers and all review; GPT does
  worker jobs through the existing Codex lane; a Grok lane is built switched
  off. Three phases, each deployable.
---

# Project Desk — a dashboard and a staff of project managers (design)

> **Status: ACCEPTED by the owner 2026-12-02** ("This sounds good"), with one
> addition asked for and then withdrawn the same day (Claude Duet, §13).
> Nothing here is built yet. Decisions the owner made in the 2026-12-02
> session are marked **(owner)**; everything else is the author's call and is
> listed again in §10 so it can be checked in one place.

## 0. What this is

The owner's ask, 2026-12-02: *"I want to see and manage my projects from a
UI/interface/dashboard instead of the terminals and markdown files."* Per
project: what is actively being worked on, what is blocked, what was recently
delivered with what it is and why it matters. One project manager per hosted
project who serves that view, takes requests directly, can create, delegate
and deliver project work, has workers whose output is graded by a separate
evaluator, can build whatever it needs to deliver, improves itself, and sits
on a timer asking "did I deliver the last request? If not, why not, how do I
remove the barrier, what do I need to build?" Managers are responsible to the
owner and can be fired.

Three things get built:

1. **The Desk** — a web app served at `dashboard.chrispiserchia.com`.
2. **The project office** — one project-manager (PM) agent per project, a
   worker → evaluator loop, and the timer.
3. **The ledger** — Postgres tables holding everything the PMs know, so the
   Desk reads a database and never a markdown file.

## 1. What was found (2026-12-02), and why it shapes the design

| Finding | Evidence | Consequence |
|---|---|---|
| The owner's real work is invisible to the server | Trailing 30 d: 508 jobs, origin `scheduler` 260 / `system` 229 / blank 19, zero from Telegram or web. Sportsbetting: 92 commits in 14 d, none tied to a job, no skills, no schedule rows | The Desk must read git history and project docs, not only `jobs` |
| The ask-tracking pipeline is Telegram-only and unused | Only `telegram_bot.py` creates a `Task`; `tasks` has no project column; the only way to answer `awaiting_user` is a Telegram thread reply; last task update 2026-08-16; nothing reads `awaiting_since` | Do not build on `tasks` (§4, approach B) |
| Today's dashboard is three tables | `web.py:738-953`: jobs, projects, schedules | Replace, keep the old page reachable |
| Owner-only items are scattered | 42 open items across 10 repos in six formats (BACKLOG "Owner actions", `DECISION-REQUEST` ledger entries, `ASK-OWNER`, `OWNER.md`, HANDOFF lists, memory notes), some contradicting each other | One "Needs you" inbox, each item verified against its primary source |
| "Why" already exists in most repos | A CHANGELOG in 10 of 10 repos; atlas entries carry What / Why / Verify; sportsbetting Summary / Files / Tests | Delivery cards cite it; a PM never invents a "why" |
| The subscription window is the scarce resource | ≈ $849 list-equivalent over 30 d against a weekly allowance bracketed at ≈ $200; the fleet was saturated for weeks in October; queue empty and zero quota pauses in the last 3 d | The timer must cost nothing when nothing changed |
| Read-only managers that dispatch gated workers already exist | INV-20 hook-enforced read-only class; dispatch MCP; INV-4 execution lane; `new-skill`, `server-patch`, `app-patch`, `deploy-director` | PMs reuse that shape; no new privilege |
| GPT works today; Grok cannot run free | Codex lane live on prod since 2026-10-21 on ChatGPT Free (≈ 10 heavy messages / 5 h); xAI has no free API credits; `grok` CLI not installed, no login | GPT is a small opportunistic worker lane; Grok ships switched off **(owner)** |
| Only Claude may review or evaluate | INV-21(b), a protected row | GPT/Grok are workers; any second opinion from them is advisory and off until the owner signs (§7) |
| The dashboard hostname has no Cloudflare Access; `static/` is public | `Caddyfile:34-36` is a bare proxy; the apex serves `static/` with `file_server` and proxies `/api/*` | App files live outside `static/`; Access is the first "Needs you" card |
| Another session commits in the same dev checkout | HEAD moved during this session | Build in a worktree on branch `desk/project-office` |

## 2. Goals, non-goals, anti-goals

**Goals (each checkable)**

- **G1 See.** Opening the Desk shows, without scrolling on a laptop, the list
  of things only the owner can unblock and one line per project (working /
  blocked / shipped counts, PM, last check).
- **G2 What and why.** Every delivery card states what shipped and why it
  matters, with evidence (commits, checks, URL) and the source of the "why".
- **G3 Ask.** A request typed to a PM is acknowledged with a plan and
  acceptance criteria (about a minute when the queue is free), then built,
  independently evaluated, deployed where applicable and written up, with no
  terminal use.
- **G4 The timer.** Every open request is checked once a minute at no model
  cost; the Desk shows the answer to "delivered? if not, why?" in words. A
  stuck request gets a diagnosis; if only the owner can remove the barrier it
  appears under "Needs you" with exact steps.
- **G5 Staff.** PMs keep lessons and a playbook, run a weekly retro, carry a
  visible scorecard, and can be fired and replaced from the Desk.
- **G6 Other models.** A PM can assign a worker job to GPT today. A Grok lane
  exists and refuses until enabled.
- **G7 Bounded.** The project office's own overhead (PM and evaluator
  sessions) stays under a visible weekly budget, default $40 list-equivalent.

**Non-goals**

- Replacing Telegram, or the atlas and moneymachine loops and their managers.
- Real-time chat. A PM reply is a queued job; about a minute, longer when the
  window is paused.
- PMs or evaluators on non-Claude models.
- New order paths or anything that touches live money (INV-22 unchanged).
- A native mobile app (the web app must be usable in a phone browser).
- A connection to Claude Duet or any other agent that reads email or the web
  and can then act on the server **(owner, 2026-12-02; §13)**.
- Migrating old `tasks` rows; multi-user access.

**Anti-goals — failure even if everything "works"**

- A board that looks busy and is wrong: stale cards, invented reasons.
- PMs that spend the subscription window talking to themselves.
- A layer that can relax its own restraints or route around review gates.
- A second inbox to babysit: "Needs you" long, vague or not actionable in one
  step.
- Any status the owner has to maintain by hand.

## 3. Constraints (binding)

1. Subscription auth only; `ANTHROPIC_API_KEY` never set (INV-3). Other
   vendors: free tiers only **(owner, 2026-08-17)**.
2. PMs are `privilege_class: read-only` (INV-20, hook-enforced). They edit no
   repo, restart nothing, deploy nothing.
3. All code still lands through the existing gates: workspace isolation
   (INV-16/17), in-session `code-review` LGTM (INV-13), the pre-push Anthropic
   gate for non-Anthropic lanes (INV-21), the deploy-authority gate.
4. Protected paths stay owner-only (MISSION §M). This design edits none of
   them; the two that should change are prepared as owner-signed diffs (§7).
5. Non-Anthropic jobs: `isolation: workspace`, a project slug with a git
   canonical outside the server repo, no MCP, no subagents, never review or
   evaluate (INV-21).
6. Production is pull-only. Anything mutable at runtime (items, messages, PM
   roster) lives in Postgres, never in a tracked file.
7. No build step runs on deploy. The app is committed, build-less files.
8. `web.py` and `telegram_bot.py` auth-check lines are not modified.
9. Tests never touch a live service (`tests/conftest.py` dead-ends both DSNs).
10. The deploy gate (`pytest`, `lint_docs.py`, `lib.py check`) stays green at
    every commit that reaches `origin/main`, because a push is a deploy.

## 4. Approaches considered

**A. A ledger, a free deterministic timer, and one parameterised PM skill
(chosen).** PM state lives in Postgres. A no-model check in the runner
advances work and wakes a PM session only on an event (owner message, work
finished, work failed, request stale). Workers and evaluators are ordinary
gated jobs. Costs nothing while idle, survives restarts, every PM write goes
through a validated tool, and the Desk is a thin reader of the same tables.

**B. Extend the existing Task / plan / `_evaluate` pipeline.** Make tasks
channel-agnostic, add a project column, treat the PM as the task's user.
Less new machinery on paper. Rejected: it couples to a 2,300-line state
machine with known traps (verdicts parsed from text markers, a Telegram-only
resume path, post-enqueue linkage races), unused since August, and it has no
place for the things the owner asked to see: work done in terminal sessions,
blockers, owner-only items, deliveries.

**C. One always-on PM session per project polling on a short interval.**
Closest to the literal picture of a manager on a timer and the most
conversational. Rejected: eight sessions waking every 15 minutes cost several
hundred list-equivalent dollars a day against a ≈ $200 weekly allowance, and
they would sit outside the runner's guards, audit log and restart handling.

**D. Keep state in each project's files and let PMs commit status.** Fits
the repo's docs-first habit. Rejected: it is the "markdown files" the owner
wants to stop reading, it needs PMs to write to repos (breaking read-only),
production is pull-only, and the web process cannot reliably read
`~/Documents` (macOS TCC).

The owner handed over the how; A is the author's pick.

## 5. Design

### 5.1 Vocabulary

| Term | Meaning |
|---|---|
| **Desk** | One managed project (or group) with one PM. Also the app's name |
| **Item** | A card on a board. Four kinds: `request` (the owner asked for it), `workstream` (in flight without a request: a scheduled loop's backlog item, a plan being executed in terminal sessions), `owner_action` (only the owner can do it), `proposal` (the PM suggests it) |
| **Work order** | One unit of dispatched work under a request: a worker job, its evaluation, its fix rounds |
| **Verdict** | The evaluator's structured pass/fail with findings and evidence |
| **Delivery** | A record of something shipped: what, why, evidence |
| **Lesson / playbook** | What a PM has learned; its operating notes for the project |
| **Tick** | The once-a-minute no-model check |
| **Wake** | A PM model session started by the tick or by an owner message |
| **Lane** | Which vendor runs a worker job: `claude`, `gpt`, `grok` |

### 5.2 Roster

Eight desks. Names and one-line voices are the author's; the owner can rename
any of them. A persona changes tone in chat and write-ups only, never content
or clarity.

A desk id is not a project slug. The runner resolves a working directory only
for slugs that exist under `projects/` and silently falls back to the server
root for anything else, so `desk.yml` maps each desk to one or more project
slugs and marks one primary. `knowledge` maps to `research` (primary),
`research-deep` and `ideas`; `platform` maps to the server repo itself. Every
work order names a project that belongs to its desk.

| Desk | Covers | PM | Voice | Existing loops it reads (does not replace) |
|---|---|---|---|---|
| `atlas` | `~/Documents/repos/atlas` | Ledger | dry, numbers first | `atlas-manager`, `atlas-evaluate`, `alpha-governor`, `atlas-quant-governor`, ~34 schedule rows |
| `sportsbetting` | `~/Documents/repos/sportsbetting` | Vig | bookmaker; quotes odds on his own ETAs | none (in-project launchd scheduler) |
| `moneymachine` | `~/Documents/repos/moneymachine` | Penny | frugal; states the cost of everything | `mm-ceo`, `mm-govern`, 3 rows |
| `pickem` | `~/Documents/repos/pickem` | Gus | league commissioner; brief | `pickem-sync` row |
| `baseball-bingo` | `projects/baseball-bingo` | Dottie | cheerful, checklists | none |
| `content-forge` | `projects/content-forge` | Quill | editor; terse | none |
| `knowledge` | `projects/research`, `research-deep`, `ideas` | Sage | librarian; cites sources | `research-report-weekly` |
| `platform` | the ai-server repo itself | Alfred | butler; formal, unflappable | `ops-`, `delivery-`, `knowledge-manager`, `system-manager`, connectors |

Static facts about a desk (repos, which skill names and prefixes belong to
it, where its state files are, default lane rules) live in a tracked
`desk.yml` at the repo root, beside `models.yml`. A job belongs to a desk by
`payload.project_slug`, else by the skill-prefix map in `desk.yml`, else to
`platform`.

The dormant desks cost nothing until spoken to: the tick is free and a PM
only wakes on an event.

### 5.3 Ledger (migration `009_project_desk`, additive only)

All new tables; no existing table changes. `alembic/applied_history.txt`
gains `009` in the same commit. (The 2026-10-05 spec pencilled `009` for an
approvals table that was never built; this takes the number.)

| Table | Holds | Notes |
|---|---|---|
| `desk_managers` | One row per PM generation: project, name, persona, generation, optional model, status `active\|paused\|fired`, brief, playbook, hired/fired timestamps, fire reason | At most one non-fired row per project |
| `desk_items` | Board cards: project, kind, title, body, why, status, `blocked_on` (`owner\|worker\|evaluation\|capability\|access\|quota\|external`), blocked reason, acceptance criteria (requests), steps + effort minutes + severity (owner actions), `source` (`owner\|pm\|collector`), `source_ref` (path, ledger id or URL), parent item, last check time and note, unproductive-wake count, next wake time, owner answer | One table for all four kinds. Statuses — request: `open → planned → working → verifying → delivered → closed`, plus `blocked`, `needs_owner`, `cancelled`; workstream: `working\|blocked\|done\|dropped`; owner action: `open\|snoozed\|done\|dismissed`; proposal: `proposed\|dismissed` (approval turns the row into a request). Open rows are unique per `(project, source_ref)` so intake can re-run |
| `desk_work_orders` | Request, sequence, worker skill, lane, title, brief (the self-contained instruction), acceptance, evaluator skill, evaluation focus, status `queued\|running\|evaluating\|passed\|failed\|cancelled`, round, max rounds, current worker and evaluator job ids, job history, verdict, findings, dependencies on sibling orders | |
| `desk_deliveries` | Project, optional item, title, what, why, why-source, evidence (commits, jobs, URLs, checks), lanes, source `request\|loop\|session`, live flag, shipped time, owner feedback (up/down + note) | |
| `desk_messages` | Per-project chat: role `owner\|pm\|system`, body, optional item and job, handled time | |
| `desk_lessons` | Project, PM generation, text, scope `project\|pm\|worker\|evaluator`, pinned, source item, retired time | Lessons outlive the PM that wrote them |
| `desk_commits` | Cache of commits per project repo: sha, author, time, subject, body, trailers, pushed, linked delivery | Written by the collector |
| `desk_events` | Append-only: actor (`owner`, `pm:<name>`, `tick`, `evaluator`), verb, subject, detail, time | Drives every timeline in the app and all wake/budget accounting |

Every job the project office enqueues carries
`payload = {project_slug, desk: {role: pm|worker|evaluator|critic, item_id, order_id}}`.

### 5.4 The tick — "did I deliver the last request?"

A no-model function run once a minute inside the runner (its own guarded
step in the existing 60 s event loop, or a sibling loop; never able to take
the runner down). `DESK_ENABLED=0` turns it into a no-op. Each run:

1. **Advance work orders** (pure bookkeeping):
   - worker job finished ok → enqueue the evaluator job;
   - evaluator recorded `pass` → order `passed`;
   - evaluator recorded `fail` and this was round 1 → enqueue a fix job with
     the findings attached verbatim (round 2), no PM involved;
   - `fail` on round 2 or later, a worker job that failed terminally, or an
     evaluator that ended without a verdict twice → order `failed`;
   - a dependent order is enqueued when the orders it depends on pass;
   - a GPT or Grok job the runner has held behind its lane pause for more
     than 30 min is cancelled and the order re-opened on the Claude lane (the
     runner requeues a rate-limited vendor job and holds it for up to an
     hour; it never fails it).

   The orchestrator owns retries for desk jobs. The runner's own escalation
   chain (up to three retry jobs) must not run outside an order's round
   accounting and budget; §8 names the two ways to arrange that.
2. **Collect** (every ~10 min): `git log` for each desk's repos into
   `desk_commits`, linking commits to work orders by a `Desk-Order:` trailer
   or by `Job:` trailer → job payload.
3. **Answer the question for every open request** and store the answer as the
   request's check note, in words, for the Desk to show. Examples: *"Not
   delivered: order 2 of 3 running 14 min; order 3 waits on it."* · *"Not
   delivered: evaluator failed order 1 twice; Vig is re-planning (woken
   16:02)."* · *"Not delivered: waiting on you — Create the Access app."*
4. **Decide whether a PM must wake**, and enqueue at most one PM job per desk
   (never while one is queued or running):

   | Trigger | Wake mode |
   |---|---|
   | Unhandled owner message, or the owner answered an owner action | `respond` (also enqueued immediately by the API, at the front of the queue) |
   | All orders of a request passed | `review` → verify and write the delivery |
   | An order failed | `review` → diagnose |
   | A request `open` with no orders after 10 min, or `working` with no live job and no progress for 2 h | `review` |
   | Commits or scheduled-loop output since the last standup, on a desk with activity | `standup`, at most once a day |
   | Sunday, on a desk that closed or failed a request that week | `retro` |

5. **Refuse to burn quota.** No system-triggered wake when: the Claude window
   is paused; queue depth ≥ 8 (kernel ops win); the desk already had 6 system
   wakes today; the trailing-7-day overhead spend (`role` in `pm`,
   `evaluator`, `critic`) exceeds `DESK_WEEKLY_BUDGET_USD` (default 40).
   Owner-message wakes are always allowed (cap 30/day). A request that a wake
   left unchanged is retried with backoff — 30 min, 2 h, 8 h, 24 h — and
   after three unproductive wakes it becomes `needs_owner` with the PM's
   written reason, and waking stops until the owner acts. Three consecutive
   failed PM jobs pause that PM and raise a high-severity owner action.

Step 3 is the literal timer the owner asked for, running 1,440 times a day
for free. The "how do I remove the barrier, what do I need to build" half is
the `review` wake, which happens only when the answer changed or went stale.

### 5.5 The PM

One skill, `pm`, used by all eight desks: `role: manager`,
`privilege_class: read-only`, `permission_mode: acceptEdits`,
`isolation: workspace` (a throwaway clone of the desk's repo; the lint rule
for Bash-holding skills requires it), tag `needs-desk-mcp`, model
`claude-opus-5`. The job description carries `desk=<id> mode=<mode>`;
`payload.project_slug` is the desk's primary project and sets the working
directory (the platform desk runs in a clone of the server repo). Everything
else — persona,
brief, playbook, lessons, open items, orders, unhandled messages, recent
commits and jobs, scorecard, the triggers for this wake, budget state —
arrives from one tool call, `desk_brief`.

It does **not** get the raw dispatch tool. Its only ways to change anything
are the tools of a new in-process MCP server (`src/runner/mcp_desk.py`), each
scoped by closure to the desk of the calling job, validated, and recorded in
`desk_events` and the job's audit log:

| Tool | Does |
|---|---|
| `desk_brief`, `desk_item`, `desk_commits`, `desk_jobs` | Read |
| `post_message` | Speak to the owner in the desk's chat |
| `upsert_item`, `update_item` | Create and maintain cards. May close an owner action only with evidence; cannot delete anything |
| `open_work_order`, `cancel_work_order` | The only dispatch channel (§5.6) |
| `record_delivery` | Write up something shipped. `why` requires `why_source`; if no source exists it must say "not recorded" |
| `record_lesson`, `update_playbook`, `set_brief` | Self-improvement |
| `record_verdict` | Evaluators only; refused unless the calling job is the order's evaluator |

A PM cannot change its own persona, model, status, budget or scorecard, and
cannot write another desk's rows.

**Modes**

- **`intake`** (at hire, and again for a successor): read the project from
  its primary sources (`desk.yml` lists them: CONTEXT, CHANGELOG, plans,
  backlogs, ledgers, owner-ask files) and populate the board: workstreams,
  blockers, owner actions (each with why it matters, what it unblocks, exact
  steps, effort, source), deliveries for the last 30 days grouped from
  commits and CHANGELOG entries, a brief, a first playbook, an introduction
  in chat. Memory notes are leads, not facts: each owner action is verified
  against the repo's own record, and a conflict is stated on the card.
- **`respond`**: read the owner's message; answer; turn asks into requests
  with acceptance criteria and work orders; apply answers to owner actions.
  An owner decision that belongs in a project's own ledger is written there
  by a small worker order in that ledger's format, citing the Desk item as
  provenance. Files a project marks owner-owned (authority, limits, budget,
  loop-constitution files) are never edited by an order: the PM hands the
  owner the exact change as an owner action.
- **`review`**: for each request named in the triggers, the stuck protocol,
  in order: (1) *Did I deliver?* against the acceptance criteria, with
  evidence. (2) *If not, why not?* Classify the barrier: worker, evaluation,
  capability, access, owner decision, quota, external. (3) *What removes it?*
  Re-brief with a changed approach, change lane or model, split the work; if
  a tool, skill, evaluator or feature is missing, open an order to build it
  (`new-skill`, `server-patch`, `app-patch`); if only the owner can act,
  raise the smallest possible owner action with exact steps. (4) Record a
  lesson when the miss is a pattern.
- **`standup`**: refresh workstreams and blockers from the sources, write
  deliveries for shipped work that has none (terminal sessions and scheduled
  loops included), re-verify open owner actions, and under the idle policy
  **propose (owner)** keep at most three proposals open, each with what, why,
  estimated cost and lane. Runs on `claude-sonnet-4-6`.
- **`retro`**: weekly; read the scorecard, evaluator failures and owner
  thumbs; update the playbook; record lessons; propose improvements.

### 5.6 Work orders: worker → evaluator → delivery

`open_work_order(item, kind, lane, title, brief, acceptance, evaluator?,
eval_focus?, depends_on?)` validates and enqueues. Rules enforced in code:

- `kind` must be on the desk's allowlist: `pm-worker` (the default Claude
  worker — a new skill modelled on `app-patch` without its stop-and-wait-for-
  approval step, because the PM's brief is the approved plan; `app-patch`
  itself ends its turn to wait in a Telegram thread for anything beyond a
  small fix), `pm-worker-gpt`, `pm-worker-grok`, `deploy-director`,
  `research-report`, `research-deep`, the build, report and research skills
  listed for that desk in `desk.yml`, and the platform kinds `new-skill` and
  `server-patch`. Never `god`, never `server-deploy` or a `*-redeploy`
  directly, never an internal `_`-prefixed kind, and never a skill on a
  trading execution path, a loop's governor or evaluator, or a manager
  (`atlas-swing-trade`, `atlas-trader-paper`, `mm-execute`, `mm-govern` and
  the like keep running on their schedules only).
- A desk can only target its own projects. Platform kinds are allowed from
  any desk — this is how a PM builds a missing agent, skill or tool — capped
  at two a week per desk and five a week for the `platform` desk, whose
  normal workers they are. They merge under the existing execution lane and
  stop at protected paths, which become owner actions.
- Worker spend is capped too: at most 6 orders per request and 8 worker jobs
  per desk per day, and a request whose worker spend passes $25
  list-equivalent pauses as an owner action ("this is costing more than
  expected — continue?"). The Desk shows requested-work spend beside the
  overhead meter.
- A `deploy-director` order is refused when the project's manifest says
  `deploy_autonomy: human-approval`; the PM gets an owner action carrying the
  what's-deploying summary instead, and the owner's Approve enqueues the
  deploy with owner origin. (Needed because the deploy gate today classifies
  a dispatched deploy as human-triggered; see §12.)
- The brief must stand alone: goal, context, constraints, acceptance. The
  orchestrator appends the trailer instruction (`Desk-Order: <id>`).

The evaluator (`pm-evaluate`, Claude, read-only, workspace clone, a different
session from the worker and never the PM) receives the request, the
acceptance criteria, the brief, the commit range, and the worker's test
evidence as the orchestrator extracts it from the worker's audit log (the
commands actually run and their results, not the worker's own claims). It
judges the diff and that evidence against the acceptance criteria, runs live
probes where the work is deployed, and calls `record_verdict` with findings
and evidence. It stays read-only and does not rebuild an environment to
re-run the suite: a clone has no virtualenv and a read-only session cannot
install one. Tests are run by the Claude worker in its clone and again by the
deploy gate, where a red result keeps the old code serving; a `desk.yml`
entry may name a `verify_command` for a project where one is proven safe to
run read-only. On the GPT lane nothing runs the suite before the deploy gate
(the vendor sandbox has no network and no environment), which is one reason
that lane is kept to small changes; a red deploy gate fails the order back to
the PM. A PM may name a different
evaluator skill per order (any skill tagged `desk-evaluator` with
`privilege_class: read-only`), so a desk can grow specialised evaluators over
time by ordering them through `new-skill`. `eval_focus` (`code`, `model
quality`, `data`, `docs`, `ops`, `ux`) steers the default one.

Round 1 fail → automatic fix round with the findings. Round 2 fail → the PM
decides (hard cap 4 rounds). All orders passed → request `verifying` → the PM
checks the request as a whole, writes the delivery, posts in chat, sets
`delivered`. The owner's 👍 closes it; 👎 with a note reopens it, records a
lesson and counts as an evaluator miss. No feedback in 7 days closes it.

Code changes still pass the existing gates inside the worker (in-session
`code-review`, post-review, pre-push gate on non-Anthropic lanes). The
evaluator is in addition to those, and checks the ask, not the diff style.

### 5.7 Lanes

| Lane | State | Used for | Limits |
|---|---|---|---|
| `claude` | default | Everything; all PM, evaluate and review work | The subscription window |
| `gpt` | live (Codex CLI, ChatGPT Free) | Small, self-contained, well-specified project changes | Project repos only (never the server repo); no MCP or subagents; every diff passes the Anthropic pre-push gate and the runner commits; ≈ 10 heavy messages / 5 h; an order held on the lane for 30 min moves to Claude (§5.4) |
| `grok` | built, **off (owner)** | Same shape as `gpt` | Refused fail-closed until `grok` is in `ROUTER_PROVIDERS_ENABLED` |

`pm-worker-gpt` and `pm-worker-grok` are thin worker skills pinned to their
provider (a dispatched job cannot move a Claude-pinned skill to another
vendor, so the pin is how a PM chooses the lane).

The GPT lane is not a quota hedge, and this design does not claim it is: each
GPT diff still costs one Claude review session, and when the Claude window is
paused the runner pops no job on any lane. Its value is a second model's
hands on small work, and finding out whether that is worth more.

**Grok lane contents:** `src/runner/executors/grok_cli.py` implementing the
executor contract (`run`, `interrupt`, existing audit kinds only, usage keys
renamed, `cli_version` stamped through `cli_version_column`), a `grok`
provider block in `models.yml`, settings for the binary and `GROK_HOME`,
telemetry forced off, `XAI_API_KEY` added to the Codex executor's denied env
names, `.grok` added to the gate's denied dirs, fixture tests, and a canary
script. **Stated limits:** it is written from documentation — the CLI is not
installed and there is no login, so nothing can be exercised until the owner
enables it; v1 uses the single-JSON output mode (final text and usage, no
live tool events) because the streaming schema is unverified; and Grok's
macOS sandbox does not block network, so its containment is weaker than
Codex's and INV-21's row needs a Grok profile sentence from the owner before
the lane is ever switched on (§7).

**Advisory critique (off).** A `pm-critic-gpt` skill can read a finished
order and write a critique that the Claude evaluator receives as one more
input. It never produces a verdict. It ships behind `DESK_VENDOR_CRITIC=0`
because INV-21(b) says non-Anthropic lanes never review or evaluate, and
whether an advisory critique is inside that rule is the owner's to say.

### 5.8 The Desk (app)

Home screen **(owner: "Needs-you inbox")**:

```
 Claude ● ok · queue 0 │ GPT ● │ Grok ○ off │ desk overhead $12 / $40 this week
┌ NEEDS YOU (3) ───────────────────────────────────────────────────────────┐
│ ▲ Props   Create the Cloudflare Access app · 2 min        [Open steps]   │
│ ▲ Atlas   Reset the runtime clone and redeploy            [Open steps]   │
│ ? MoneyM  crypto B-0008: close cross-exchange-spot?       [Answer]       │
├ PROJECTS ────────────────────────────────────────────────────────────────┤
│ ● Atlas    3 working · 0 blocked · 5 shipped (7d)   Ledger  B+  40 s ago │
│ ▲ Props    2 working · 1 blocked · 3 shipped (7d)   Vig     A-  40 s ago │
│ ○ Pickem   idle · last shipped 8 weeks ago          Gus     —            │
└──────────────────────────────────────────────────────────────────────────┘
```

Screens:

1. **Home** — fleet strip; "Needs you" sorted by severity then age (each row
   expands to why it matters, what it unblocks, exact steps with copy
   buttons, source; actions Done / Answer / Snooze / Dismiss); one row per
   desk.
2. **Project** — PM header (name, voice, grade, generation, the last check
   in words); three columns Working / Blocked / Delivered; a "suggests" strip
   of proposals with Approve / Dismiss; the chat docked right with a
   composer; a raw, live activity feed of commits and jobs underneath, so
   the truth is visible even when a card is stale. Every card shows its
   "as of" time.
3. **Item** (drawer) — the owner's words, the plan and acceptance criteria,
   the work-order timeline (lane badge, model, round, verdict and findings,
   cost, link to the job's live transcript), the check history, actions
   Cancel / Reprioritise / Nudge. A delivery shows What / Why (with source) /
   Evidence / who built it / cost, and 👍 👎.
4. **Staff** — every PM: grade with its inputs, 30-day numbers, lessons,
   playbook, generation history, Pause and Fire.
5. **Job** — a new screen over the existing `GET /api/jobs/{id}` JSON
   (status, cost, the last audit events), refreshed by polling. The existing
   stream endpoint takes its token in the URL and is not used.

Build: build-less ES modules committed under a top-level `desk_app/`
directory (not `static/`, which the apex publishes without auth), one small
vendored UI library, no CDN. Served by FastAPI at `/desk` on the dashboard
hostname behind the existing token check; `/` leads there and the old page
stays at `/classic`. Data refreshes by polling (5–10 s on the visible view);
no new streaming endpoint. Usable at phone width.

API, all under `/api/desk` in a new `src/gateway/desk_api.py` router whose
auth dependency delegates to the unchanged `web._check_auth`: `GET /home`,
`GET /projects/{slug}`, `GET|POST /projects/{slug}/messages`,
`GET /items/{id}`, `POST /items/{id}/actions`
(`approve|answer|done|snooze|dismiss|cancel|reopen|nudge`),
`GET /deliveries`, `POST /deliveries/{id}/feedback`, `GET /managers`,
`POST /projects/{slug}/manager/{fire|pause|resume}`, `GET /fleet`. The web
process only reads and writes Postgres and enqueues PM jobs; it never reads a
repo.

### 5.9 "Needs you"

An owner action exists only if the owner alone can do it (a decision, a
credential, a by-hand step, a protected-path approval). It must carry: why it
matters, what it unblocks, the exact steps or the exact question, an effort
estimate and a source. It is created by a PM (intake, standup, the stuck
protocol) or by the tick (PM failing, budget exhausted). High-severity
actions also send one Telegram message through the existing outbox; the rest
live only in the Desk. Failed desk jobs do not send the usual failed-job
Telegram message (the outbox makes every failed job eligible today); the
Desk and the tick are where those failures are handled. Standup re-verifies each open action against its
source and closes those the world has already resolved, with evidence.

### 5.10 Getting better, grades, firing

- **Lessons** are written after a failed evaluation round, a 👎, a dismissed
  proposal or a stuck request, and the latest twenty plus the pinned ones
  ride in every brief.
- **Playbook**: the PM's own notes on how this project ships — which worker
  and lane work, what the test gate needs, known traps.
- **Retro**: weekly, as above.
- **Scorecard**, computed on read over 30 days from the ledger, counting only
  what the PM controls (time blocked on the owner is excluded): share of
  requests delivered, median time to deliver, first-pass evaluation rate,
  👍/👎 ratio, oldest stuck request, unproductive wakes, board freshness,
  overhead spend. A letter grade with its inputs shown; "not graded yet"
  under three closed requests.
- **Firing** is the owner's alone, from the Staff screen, with a reason. It
  (1) marks the PM fired and keeps its record; (2) pins the reason as lesson
  one for the successor; (3) archives the playbook — the successor starts
  with none but inherits every project lesson; (4) hires generation n+1 under
  a new name and voice (from a bench in `desk.yml`, or typed), optionally on
  a different model; (5) runs a fresh intake that re-reads the project and
  re-verifies every open card, and has the successor state what it will do
  differently. Work in flight continues: orders belong to requests. The
  monthly CEO agent reads the scorecards and may *recommend* a replacement as
  an owner action; it cannot fire.

### 5.11 Security and safety posture

- No new privilege. PMs are read-only by hook; workers are the existing gated
  skills; deploys go through the existing gate; INV-22 is untouched and PMs
  are told so in the skill body.
- A PM cannot widen its own powers: allowlists, budgets and the roster are in
  tracked config or owner-only API actions.
- The Desk raises what one shared token can do (approve, answer, fire). The
  token check is unchanged, and the first owner action seeded at launch is
  "Put Cloudflare Access in front of `dashboard.chrispiserchia.com`".
- The apex hostname proxies all of `/api/*` to the gateway. The builder
  checks whether anything but the landing page's `/api/projects/public`
  depends on that and, if nothing does, narrows the proxy to that one path
  (a Caddy change plus reload); if in doubt it is left alone and raised as an
  owner action.
- Kill switches: `DESK_ENABLED=0` (tick no-op, API read-only), per-PM pause,
  `DESK_VENDOR_CRITIC`, the provider enable list.

### 5.12 Org and docs

A new division `project-office` (`.context/org/divisions/project-office/
CHARTER.md`) claims `pm`, `pm-evaluate`, `pm-worker`, `pm-worker-gpt`,
`pm-worker-grok`, `pm-critic-gpt`. PMs do not replace the division managers: those tune the
machine weekly; a PM answers to the owner for one project's requests. New
module docs: `.context/modules/desk/`. Rows added to `SYSTEM.md`, the runner
and gateway `CONTEXT.md`, `SKILLS_REGISTRY.md`, `INDEX.md`, `docs/README.md`;
`lib.py index` re-run.

## 6. Phases

Each phase is a branch merged to `main` only with the gate green and a
`code-review` LGTM, and reaches production by the normal push → deploy. The
owner is told before each push, because a push is a deploy.

| Phase | Contents | Done when |
|---|---|---|
| **1 — See** | Migration 009, `src/desk/` (ledger, collector, tick steps 2–3), `mcp_desk`, the `pm` skill with `intake`, `respond` and `standup`, `desk.yml`, the API and app (Home, Project, Item, Job), the eight PMs hired and intake run (the four active desks first) | The owner opens the Desk and every desk shows a board populated from primary sources; "Needs you" is seeded and each card verified; the last 30 days of deliveries carry a sourced "why"; a question typed to a PM gets an answer; a request typed to a PM is recorded with acceptance criteria |
| **2 — Ask → delivered** | Work orders, the orchestrator (tick steps 1, 4, 5), `pm-worker`, `pm-evaluate`, fix rounds, `review` mode and the stuck protocol, backoff and budgets, deliveries from requests, `pm-worker-gpt`, feedback buttons | One real request on a real project goes from typed to 👍 with no terminal use; one order is failed by the evaluator and fixed in round 2; one GPT-lane order lands on a project repo; one deliberately impossible request ends as a clear owner action instead of a loop |
| **3 — Staff** | Lessons, playbook, `retro`, proposals, scorecards and the Staff screen, fire and rehire, the CEO recommendation, the Grok executor (off), the advisory critic (off) | A retro produces a lesson and a proposal; firing a PM produces a successor that re-verifies the board; the Grok lane passes its fixture tests and refuses on production; grades show their inputs |

Stopping after any phase leaves something whole.

## 7. Only the owner can do these

| # | Item | When | Why it is the owner's |
|---|---|---|---|
| S1 | Approve this design — **done 2026-12-02** | now | — |
| S2 | One-time intake spend: eight sessions, estimated $40–80 list-equivalent of the subscription window (nothing billed) | phase 1 | It competes with the atlas loops for that week |
| S3 | Commit a prepared two-line change to `.context/org/ORG.md`: the new division in the index, and one sentence acknowledging that a PM's desk ledger is a second write channel beside gated dispatch | phase 1 | The file is hook-protected. Nothing breaks without it; the org chart just lags |
| S4 | Put Cloudflare Access in front of the dashboard hostname | phase 1, first "Needs you" card | Account-level, by hand |
| S5 | Say whether an advisory critique from GPT is inside INV-21(b); if yes, sign a one-sentence clarification of that row | phase 3, optional | Protected row |
| S6 | To switch Grok on later: install the CLI, log in or add a key, sign the Grok sandbox sentence in INV-21, add `grok` to the enabled providers, run the canary | whenever wanted | Money rule + protected row |

## 8. Left to the builder

Exact column types and indexes; module boundaries inside `src/desk/`; whether
the tick is a step in the event loop or a sibling loop; prompt wording of
`pm` and `pm-evaluate`; grade weights (inputs must stay visible); polling
intervals; the visual design (use the frontend-design skill; build-less);
which small UI library to vendor, or none; how `/` hands over to `/desk`;
test layout; the exact budget defaults; which low-risk real request is used
for the phase 2 acceptance run (agree it with the owner); the exact list of
dispatchable skills per desk in `desk.yml`, within the rule in §5.6.

One requirement with two acceptable mechanisms: retries of desk jobs belong
to the orchestrator. Either the runner skips its escalation chain for jobs
carrying `payload.desk` (a small change in `main.py`), or the orchestrator
follows the escalation chain and counts each retry against the order's
rounds and the budget. A retry that the order does not account for is a bug.

The builder must verify before relying on it: that the runner process can
read the dev clones under `~/Documents/repos` for the collector (it runs
jobs there today; if not, read each runtime clone's remote-tracking refs
after `git fetch`); that a front-of-queue enqueue helper exists for
owner-message wakes; and that no client depends on the apex `/api/*` proxy.

## 9. Risks

| Risk | Mitigation |
|---|---|
| Cards drift from the truth | Raw activity feed is always live; every card shows "as of" and a source; daily standup; intake and standup verify against primary sources |
| Quota burn | Free tick; one PM job per desk at a time; daily and weekly caps; backoff; kernel-first yielding; kill switch |
| A PM loops without progress | Unproductive-wake counter → owner action → waking stops |
| Evaluator rubber-stamps | Separate session, evidence-required verdict, the PM's final check, the owner's 👎 counted as an evaluator miss, existing code-review gates unchanged |
| Collisions with scheduled loops in the same repos | PMs never write; workers use per-job clones and rebase before push |
| GPT lane too small to matter, and no help when Claude is paused | Stated plainly in §5.7; treated as opportunistic; held orders move to Claude |
| Runaway worker spend on one request | Order and daily job caps; the $25 pause; requested-work meter |
| Grok executor wrong on first contact | Off by default; canary before enable; limits stated in §5.7 |
| More power behind one token | S4; apex proxy narrowing |
| Size | Three phases, each whole; this document is the only spec |

## 10. Calls the author made (check these)

1. One `pm` skill serves all desks; identity comes from the ledger.
2. Eight desks; `research`, `research-deep` and `ideas` share one; the
   server itself gets one.
3. PM names and voices in §5.2.
4. PMs sit beside the existing atlas and moneymachine managers, not above or
   instead of them.
5. PMs dispatch only through `open_work_order`, never the raw dispatch tool.
6. A new `pm-worker` skill is the default Claude worker (`app-patch` stops
   to wait for approval in Telegram, which a desk order cannot give).
7. Evaluator on Claude and read-only: it judges the diff, the worker's
   recorded test evidence and live probes, and does not re-run the suite.
   Round 1 fix is automatic, round 2 goes to the PM.
8. Chat is a queued job (about a minute), not a live session.
9. Budget defaults: $40/week overhead, 6 system wakes per desk per day,
   backoff 30 min / 2 h / 8 h / 24 h, three unproductive wakes then escalate.
10. The old dashboard stays at `/classic`.
11. Telegram gets only high-severity "Needs you" items.
12. GPT for small self-contained work only; never on the server repo.
13. The Grok executor uses the single-JSON output mode in v1.
14. Firing keeps lessons and drops the playbook.
15. The apex `/api/*` proxy is narrowed if nothing depends on it.
16. PMs cannot dispatch trading-execution skills, loop governors or managers;
    those stay on their schedules.
17. Platform-kind orders: two a week per desk, five for the `platform` desk.
18. Worker caps: 6 orders per request, 8 worker jobs per desk per day, and a
    pause for the owner at $25 list-equivalent per request.
19. A deploy on a `human-approval` project always becomes an owner action.
20. Failed desk jobs do not send the usual Telegram failure message.

## 11. Relation to earlier documents

`spec-2026-10-05-observability-and-trading-unblock` (proposed; phase 1 built)
planned a laptop app at `/app` and listed "a chat room of personas" as a
non-goal. The owner's 2026-12-02 ask reverses that non-goal for project
managers specifically. This spec takes over that document's laptop surface;
its approvals, lanes and cards remain proposals there, and where the two
overlap this one is current. `plan-2026-07-28-management-hierarchy` and
`plan-2026-07-31-autonomous-execution` are unchanged and are what this
design stands on.

## 12. Found while designing, not fixed here

These are existing behaviours the recon turned up. They are outside this
design; each is seeded as a card on the `platform` desk at intake.

- The deploy-authority gate classifies a deploy dispatched through the
  dispatch MCP as human-triggered (`delivery.py` `_AUTONOMOUS_PREFIXES` does
  not list `dispatch-mcp`), so a dispatched deploy passes even on a project
  whose manifest says `human-approval`. The Desk enforces the manifest for
  its own orders (§5.6); the underlying classification is unchanged.
- The job stream endpoint has no `_check_auth`, takes the token in the URL
  and compares it with `!=`.
- Schedule rows created with Telegram `/schedule` get `next_run_at` NULL and,
  as far as the recon could find, never fire.
- No audit event records "pushed commit X to repo Y" for Claude-lane jobs.

## 13. Considered and declined: Claude Duet (owner, 2026-12-02)

The owner asked whether the Desk could be integrated with Claude Duet,
Anthropic's background agent app (research preview since 2026-10-21). Facts
checked the same day against Anthropic's help page and announcement:

- Duet uses the connectors already connected on the Claude account, checks
  them every few hours, sends a morning brief, and can be messaged by text or
  voice. It also has its own browser in the cloud.
- It reads content written by other people (email, web pages). Anthropic's
  own page says such content can carry instructions meant to mislead it and
  that no defence is perfect.
- The only way in would be a custom connector: a remote MCP endpoint on this
  server, reachable from Anthropic's cloud on the public internet, with its
  own credential. Neither Anthropic page says whether custom connectors work
  in Duet or whether its background checks use them.
- Duet's work is charged to the same plan limits the server's jobs run on.

**Decision (owner):** not built. The owner will reconsider only if Duet can
be set up to take direct messages from the owner and nothing else, with no
email or web reading behind the same agent. As documented on 2026-12-02 it
cannot: connectors are shared with the whole Claude account, no per-app
switch for Duet is described, and the browser is built in.

**Standing rule this sets for the Desk:** no agent that reads inbound content
from other people gets a path to message a PM, answer a card or start work.
The Desk's own chat and Telegram remain the only ways a request reaches a PM.
The community "Duet bridge" (a connector into Claude Code sessions on the
Mac) was ruled out for the same reason and because it bypasses the evaluator
and review gates.

If this is reopened, the starting point is a one-tool stub connector to
measure what Duet actually calls and when, before anything else is designed.

## 14. Owner decisions, 2026-12-03 (asked in an interview after phase 1 was built)

| Question | Decision |
|---|---|
| Deploy phase 1? | Yes — pushed 2026-12-03 (`3aee4b1`). |
| How do the briefings start? | All eight, one at a time, each board checked before the next; `sportsbetting` first. |
| How does the owner find out about a new "Needs you" card? | Telegram, urgent (severity `high`) only, built now rather than in phase 3 (§5.9; moved out of the phase 3 row of §6). |
| What happens when a delegated request passes its checks (phase 2)? | Follow each project's own deploy rule, as designed in §5.6: `gated-auto` projects go live and the manager reports; `human-approval` projects and protected paths wait for the owner's Approve. |
| Who fires a manager (phase 3)? | Only the owner, with a recommendation from the monthly review (§5.10 as written). No automatic firing. |
| Is a queued chat (an answer in one to three minutes) acceptable? | Yes (§10 call 8 stands). No quick path, no live session. |
| May GPT write an advisory critique (S5)? | Not now. GPT builds only; revisit once the GPT lane has completed real orders. `DESK_VENDOR_CRITIC` stays `0` and INV-21 is unchanged. |
| (2026-12-04) May the two defects in the protected `skills/server-deploy/SKILL.md` be fixed? | Yes, both (trailer `ap-server-deploy-20261204`). |
| (2026-12-04) Run the Pickem sync by hand? | Yes — done, standings current. |
| (2026-12-04) What does "urgent" mean for alerts? | Keep it as the managers judged; no change to their instructions. |
| (2026-12-04) What next? | Start phase 2 now. First end-to-end runs: the Props documentation fix, then the stale-player guard. Models: Opus 4.8 builds, Opus 5 checks. |
| (2026-12-04) The first delivery (Props notes fix)? | Good — closed. |
| (2026-12-04) Weekly office budget? | $100 a week (was $40), list-equivalent. |
| (2026-12-04) A link to the card in urgent Telegram alerts? | Yes: `DESK_PUBLIC_URL=https://dashboard.chrispiserchia.com`. |
| (2026-12-04) Will cards always be chores for me, or will managers ask for approval? | Build Suggestion cards next, ahead of the GPT lane: a manager says what it would do and why, Approve turns it into a request it carries out; at most three open per manager; every board re-sorted into "only you", "decide" and "I can do this". |
| (2026-12-04) Talk to a manager directly, in the window? | Make the Desk chat live (the reply appears as it is written, follow-ups in seconds), after Suggestion cards. This reverses "no live session" of 2026-12-03. Plan: `plan-2026-12-04-project-desk-suggestions-and-live-chat`. |

