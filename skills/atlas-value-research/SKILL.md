---
name: atlas-value-research
description: Weekly value-advisor research cycle — ONE pre-registered card under value/evaluation/PROTOCOL.md improving the screen/thesis machinery (universe breadth, TTM EBIT, consensus source, sector map). Additive write surface; adversarially validated; ledger + trials close-out. Dispatch for the atlas-value-research schedule.
model: claude-opus-5
effort: high
permission_mode: bypassPermissions
required_tools: [Read, Write, Edit, Bash, Glob, Grep, Task]
max_turns: 120
isolation: workspace
subagents: [code-review]
post_review:
  trigger: always
role: worker
division: atlas
privilege_class: guarded-writer
context_files: ["skills/atlas-value-research/GOTCHAS.md"]
tags: [atlas, value, advisor, research, scheduled-capable]
---

# atlas-value-research — one card, honestly closed

ONE cycle under `value/evaluation/PROTOCOL.md` (read in full; binding).
Timer discipline: 45-minute close-out jump; honest INCOMPLETE beats
timeout. The turn cap is 120 and you cannot see your turn count, so the
clock is the only seal you can act on — and a commit is not done until its
push has landed (2026-12-01 committed C-0009 at its 103rd call and died in
the rebase; all three runs since 11-03 ended at the old cap of 80 the same
way). Anchor every Bash call on the absolute workspace path (`pwd` once;
the guard hook allows your own workspace path): `cd "<ws>/value" && …`. The D-0001 ledger entry lists the founded backlog: universe
breadth (~77 → hundreds, with UNMEASURABLE-rate tracking), TTM-EBIT
refinement, consensus-delta source, financials-sector sleeve, PEAD overlay
once FINNHUB_TOKEN lands.

Roles as in swing-research: analyst seals the card (Criteria observables
mandatory) → engineer executes exactly → adversarial validator →
risk-officer on any gate/threshold-loosening diff (loosening a suggestion
gate is a risk-surface change — auto-escalate; NEVER weaken the earnings
veto or obligation-based sizing, those are owner-owned doctrine) →
documentarian closes out.

Write surface: additive config versions, `value/evaluation/*` appends,
scratch under `value/research/`, NEW tests, the `CHANGELOG.md` entry.
Never: screen.yaml thresholds (propose via DECISION-REQUEST), CLAUDE.md,
test_no_order_path.py, tradingcore/*, this skill — including its staging
copy under `integrations/ai-server/skills/` (12-01 edited and then
reverted it, four calls for nothing).

Gates, then ONE call for commit + rebase + push: `cd "<ws>/value" &&
.venv/bin/python -m pytest -q` green; code-review LGTM; then
`cd "<ws>" && git add <the files you wrote> && ! git diff --cached -U0 | grep '^+' | grep -iE '(api[_-]?key|secret|password|token)[a-z_]*[[:space:]]*[=:][[:space:]]*[^[:space:]]{16,}' && git commit -q -F <msg file with the Value-Cycle: and Job: footers> && git pull --rebase origin master && git push origin master && git log --oneline -1`.
The commit exists once the chain reaches `git commit`: a `CHANGELOG.md`
conflict → keep both entries, `git add CHANGELOG.md && git -c core.editor=true rebase --continue && git push origin master`;
a rejected push → `git pull --rebase origin master && git push origin master`.
Never rerun the whole chain; still failing → report the divergence, never
force. ruff is NOT a value gate — `value/pyproject.toml`
`[dev]` is pytest only, and there is no ruff in the value venv; do not hunt
for one (12-01 spent thirteen calls on that).

## Gotchas

Pre-loaded from `skills/atlas-value-research/GOTCHAS.md` — trials.jsonl BEFORE verdict;
sealed files are superseded, never edited; 45-minute close-out timer;
owner-owned doctrine (limits/vetoes/sizing) is proposal-only territory.
