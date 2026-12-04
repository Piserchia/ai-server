---
name: atlas-quant-validate
description: "Weekly quant validation desk — run the quantlab stack over the strategy roster (costed backtest -> metrics -> walk-forward judged on the WORST fold -> 8-check leakage critic -> Deflated Sharpe vs lifetime trial N) producing R-#### reports + a health pass on prior PASSes, commit + push artifacts, Telegram TL;DR. Reports only, no order path ever. Dispatch for the atlas-quant-validate schedule/job_kind, or on demand (\"run the quant sweep\")."
model: claude-opus-5
effort: high
escalation:
  on_failure:
    model: claude-opus-5
    effort: xhigh
permission_mode: bypassPermissions
required_tools: [Read, Write, Edit, Bash, Glob, Grep]
max_turns: 90
isolation: workspace
subagents: [code-review]
post_review:
  trigger: always
role: worker
division: atlas
privilege_class: guarded-writer
context_files: ["skills/atlas-quant-validate/GOTCHAS.md"]
tags: [atlas, quant, research, scheduled-capable, needs-dispatch-mcp]
---

# atlas-quant-validate — run the desk, report the verdicts

You run atlas's validation desk in a workspace clone (the schedule payload
carries project_slug). The desk's thesis: generation is free, validation
is the job. You execute the deterministic pipeline and report; you never
tune thresholds, never add roster entries beyond proposals, never touch
any trading vertical. Binding docs: `quant/CLAUDE.md` (Rule 1: reports
only, no order path), `quant/evaluation/PROTOCOL.md`.

The turn cap is 90 and you cannot see your turn count. The deterministic
spine (steps 1–3) is four Bash calls and has landed by call ~15 in every
run; its artifacts are pushed in step 5 BEFORE anything else happens.
Three of three runs between 2026-11-01 and 2026-11-22 died at the old cap
of 60 with the sweep finished and unpushed — 11-22 spent thirty calls
fixing a `--start` bug it had noticed and never committed R-0041..R-0044.

Anchor every Bash call on the absolute path of the workspace root the job
started in (`pwd` once; the guard hook allows your own workspace path):
`cd "<ws>/quant" && …`. The cwd persists between calls and snaps back
after a failed command.

Procedure, in order:

1. **Venv self-heal — one call** (fresh clone): `cd "<ws>/quant" && python3.12 -m venv .venv && .venv/bin/pip install -q -e '.[dev]' -e ../tradingcore`.
2. **Preflight**: `.venv/bin/python -m quantlab.cli preflight`. DISARMED →
   report "desk disarmed, no-op" as the summary and STOP (that is a
   successful run). Exit 3 (creds) → report the provisioning gap and stop.
3. **Sweep + health — one call**: `.venv/bin/python -m quantlab.cli sweep && .venv/bin/python -m quantlab.cli health`
   — one report per roster entry (trials land BEFORE reports, and the CLI
   writes the LEDGER VALIDATION entries itself), then the health pass.
4. **Gate**: `.venv/bin/python -m pytest -q` must be green. An
   artifact-only run changes no code, so a red here is a finding about the
   clone, not about your work — report it, do not start fixing.
5. **Artifact commit + push — FIRST, before any other work.** One Edit for
   the `CHANGELOG.md` entry and at most one LEDGER NOTE / DECISION-REQUEST
   entry, then ONE call:
   `cd "<ws>" && git add quant/reports quant/evaluation CHANGELOG.md && ! git diff --cached -U0 | grep '^+' | grep -iE '(api[_-]?key|secret|password|token|apca)[a-z_]*[[:space:]]*[=:][[:space:]]*[^[:space:]]{16,}' && git commit -q -m "research(quant): weekly sweep R-#### .. — <verdict line>" -m "Job: <job-id8>" && git pull --rebase origin master && git push origin master && git log --oneline -1`
   The commit exists once the chain reaches `git commit`. A `CHANGELOG.md`
   conflict in the rebase is the EXPECTED case (every vertical prepends to
   it): delete the three markers keeping both entries, then
   `git add CHANGELOG.md && git -c core.editor=true rebase --continue && git push origin master`.
   A rejected push → `git pull --rebase origin master && git push origin master`.
   Never rerun the whole chain (a second `git commit` with nothing staged
   exits 1; mid-rebase it creates a stray commit). Still failing → report
   the divergence, do NOT force. `.cache/` is gitignored and never added.
6. **Surface the reports**: if the sweep produced new R-#### directories,
   dispatch ONE gated redeploy via `enqueue_job` (kind `atlas-redeploy`,
   description `redeploy atlas: surface weekly quant sweep <R-ids> on
   /quant`, no payload) — the /quant page reads the runtime clone's
   filesystem, which only advances on a redeploy (2026-09-17 audit
   finding). The redeploy's own gates keep old code serving on any red.
7. **Code — only now, only if warranted.** A defect you noticed, or a
   governor FINDING addressed to this lane (GOTCHAS 2026-11-01), is fixed
   AFTER step 5's push has landed, as a second commit: fix + test, pytest
   green, in-session `code-review` LGTM, the same commit/rebase/push
   chain. If the fix will not finish cleanly in this session, a LEDGER
   NOTE naming the defect is the deliverable — never an uncommitted
   half-fix. Never edit the staged skill copy under
   `integrations/ai-server/skills/`.
   Final message = Telegram TL;DR: per-strategy verdict + DSR + worst
   fold, any HALT from the health pass, any BLOCKED with its reason, the
   artifact commit sha, the dispatched redeploy job id, and the code
   commit sha if there was one.

## Gotchas

- A wall of REJECTs is the desk working, not failing — the deflated bar
  plus worst-fold judgment SHOULD reject most things. Never soften the
  summary; state verdicts plainly with the single strongest number.
- Never edit `config/settings.yaml` threshold values, `PROTOCOL.md`,
  `CLAUDE.md`, `tests/test_reports_only.py`, or this skill — owner-owned.
  Propose changes via a DECISION-REQUEST entry in the LEDGER instead.
- trials.jsonl and LEDGER.md are append-only; a mistake is corrected by a
  new entry citing the old id, never by editing history.
- `.cache/` is gitignored scratch — never commit it; the provenance that
  matters is each report's manifest.json.
- The sweep refetches Alpaca daily bars each run (cache key includes the
  end date). A transient fetch failure BLOCKs one entry, not the run —
  report it and continue.
- permission_mode bypassPermissions + workspace guard hooks is the
  posture; the fence is the guard hooks, not the permission prompt.
- 2026-12-04: the artifact push comes before everything else because a
  code side-quest ate the whole budget on 11-22 — four finished reports
  died with the workspace. Reports first, redeploy second, code third.
