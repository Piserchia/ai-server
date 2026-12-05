---
id: charter-delivery
type: charter
status: living
date: 2026-07-28
supersedes: []
superseded_by: null
summary: >-
  Delivery division (manager delivery-manager): turn a natural-language ask
  into a live, documented, deployed project and keep hosted projects healthy
  across their lifecycle (MISSION objectives C/D).
---

# Charter — Delivery division

**Manager:** `delivery-manager`
**Charter (goal):** turn a natural-language ask into a live, documented, deployed
project, and keep hosted projects healthy across their lifecycle
(create → host → deploy → verify → update → retire). MISSION objectives C/D:
"`/task new project: …` → live public project in <10 min, no further input."

## Roster

| Agent | Role | Privilege | Purpose |
|---|---|---|---|
| `delivery-manager` | manager | read-only | Weekly delivery review: lifecycle gaps → proposals (Tue 06:00) |
| `new-project` | worker | prod-operator | Scaffold → host → register a new project (dev-repo topology) |
| `app-patch` | worker | guarded-writer | Modify an existing project (workspace clone + guards) |
| `project-evaluate` | worker | guarded-writer | Read a project, produce manifest + standard CONTEXT.md |
| `project-redeploy` | worker | prod-operator | Contract-driven deploy of any project (gates, restart) |
| `project-update-poll` | worker | prod-operator | Run a project's `on_update` command (scheduled, cheap) |
| `code-review` | worker | read-only | Review diffs for correctness/security/style (QA) |
| `_evaluate` | worker | read-only | Acceptance QA: verify work against criteria → pass/fail |
| `pickem-sync` | worker | prod-operator | Run the pickem CBS sync on the live checkout 4x/week; alert on AUTH_EXPIRED (exit 2) and reconcile mismatch (Sun/Mon/Tue/Fri 09:00) |
| `pickem-analysis` | worker | content | Write one player's ~300-word pick'em analysis on demand and POST it back to the site's internal callback (visitor-triggered, not scheduled) |
| `pickem-chart` | worker | content | Turn one visitor's plain-language chart request into a sandboxed SQL query + chart spec, verified by `pickem-chart-check`, then POST it back (visitor-triggered, not scheduled) |
| `pickem-chart-check` | worker | read-only | Tool-less subagent: grades `pickem-chart`'s SQL + spec against the glossary and the player's stat totals; never dispatched as a job of its own |
| `props-quant-review` | worker | read-only | Independent validator of one props promotion candidate or month: reads its evidence pack, returns approve/veto (or ok/concern/recommend_revert) in its final message; can only block (project-triggered, not scheduled) |

## Standards

- Dev-repo topology is the default; the runtime clone is pull-only (guards deny
  writes). Consumers stay coherent with it (EVALUATION Batch 3).
- **Registration is owned by `new-project`** — both at creation (scaffold→host
  runs `register-project.sh`) and as drift-repair: "register existing project
  <slug>" dispatches `new-project` in register-only mode (validate manifest →
  register → verify healthcheck). The reconciler routes registration drift here.
- **Project-specific operational workers live here** unless the project is big
  enough to have its own division (atlas and moneymachine today). `pickem-sync`,
  `pickem-analysis`, `pickem-chart` and `pickem-chart-check` are the pickem
  dashboard's four: one keeps its data fresh, one serves its visitor-triggered
  AI panel, and the chart pair builds+checks visitor-triggered charts. All are
  report-or-post only — none may edit the project.
- `props-quant-review` is the props (sportsbetting) project's reviewer: the
  project's promotion path queues it to judge a serving change or a month, and
  its verdict can only block a change, never make one.
- "and deploy" is a real subtask (`project-redeploy`), not implied.
- Every project carries a valid `delivery` contract (lint-enforced).
- "Done" means evidence-checked by `_evaluate`, not claimed.

## Cadence

Weekly (delivery review). Event: repeated `app-patch`/`project-redeploy` failures.

## Feedback / reports

Reads division-scoped job outcomes + `.context/PROJECTS_REGISTRY.md`; writes `REPORT.md`.
