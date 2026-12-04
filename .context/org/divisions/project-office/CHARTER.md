---
id: charter-project-office
type: charter
status: living
date: 2026-12-02
supersedes: []
superseded_by: null
summary: >-
  Project Office division: one project-manager agent (`pm`) per desk of the
  owner's Project Desk. Each keeps its desk's board true from primary
  sources, answers the owner in the Desk chat and records requests. Read-only;
  answers to the owner directly, not to a division manager.
---

# Charter — Project Office division

**Manager:** none. Each `pm` answers to the owner directly, for one desk.
The division managers and the CEO agent tune the machine on a weekly and
monthly rhythm; a project manager answers for one project's board and the
owner's requests on it, every day. A project manager does not replace
`atlas-manager`, `mm-ceo` or any other manager, and does not direct them.

**Charter (goal):** the owner can open the Desk and see, per project, what
is being worked on, what is blocked, what shipped and why, and the short list
of things only they can unblock — and can type a question or a request to
the project's manager. Spec:
`docs/superpowers/specs/2026-12-02-project-desk-design.md` (accepted by the
owner 2026-12-02). Roster of desks, names and voices: the repo-root
`desk.yml`.

## Roster

| Agent | Role | Privilege | Purpose |
|---|---|---|---|
| `pm` | manager | read-only | Project manager for ONE desk (`desk=<id> mode=<intake\|respond\|standup\|review>`): reads the project's primary sources, git history and jobs; writes its desk's cards, deliveries, chat replies and brief through the `desk` MCP tools (the desk ledger, `desk_*` tables); cannot edit a repo, dispatch a job, deploy or restart anything. |
| `pm-worker` | worker | guarded-writer | Builds ONE work order a manager opened: works in a clone of the project, tests through the `DESK-TEST` idiom, runs the `code-review` subagent, commits with the order's `Desk-Order:` trailer and pushes. No desk tools, no dispatch, no deploys; never waits for approval (the brief is the approved plan). |
| `pm-evaluate` | worker | read-only | Judges ONE work order's commits against its acceptance criteria and records exactly one verdict through `record_verdict` (its only write). Anthropic models only (INV-21). Any skill tagged `desk-evaluator` with this privilege may be named as an order's evaluator. |

The GPT-lane worker (`pm-worker-gpt`) is listed here when it exists (phase 2,
milestone 2).

## Standards

- **Read-only, by hook** (INV-20). A project manager's only write channel is
  its own desk's ledger, through tools that take the desk from the job, never
  from an argument.
- **True or absent.** Every card cites a primary source; a card that cannot
  be verified is not on the board.
- **No invented why.** A delivery's why is read from the CHANGELOG, the
  commit or the owner's words, and its source is recorded; otherwise it says
  `not recorded`.
- **Owner actions are actionable.** Why it matters, what it unblocks, exact
  steps or the exact question, effort, source — or it is not raised.
- **Bounded.** The division's own sessions stay under a weekly budget
  (default $40 list-equivalent, `DESK_WEEKLY_BUDGET_USD`); past it the tick
  wakes no manager on its own. An owner message always does.
- **No order path** (INV-22). A project manager never places, prepares or
  recommends an order or a move of money.
- **Firing is the owner's.** No agent hires, fires or replaces a project
  manager.

## Cadence

On an owner message (within a minute or two when the queue is free); a
standup at most once a day per desk, only when something happened there.

## Kill switch

`DESK_ENABLED=0` in the server `.env`: the tick wakes nobody and the Desk API
is read-only.
