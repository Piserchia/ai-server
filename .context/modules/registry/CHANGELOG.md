# Changelog: registry

<!-- Newest entries at top. Every session that modifies this module appends here. -->

## 2026-12-13 — `atlas-stock-decisions`: weekday pre-open digest of the atlas decision board (owner request)

**Agent task**: owner asked for technical and sentiment analysis on every stock he owns and watches, to support buy/sell decisions. The scoring lives in atlas (`dashboard/atlas_dash/sentiment.py` + `decisions.py`, migration 0064, `/decisions` page, nightly in market-layers); this skill is the phone-facing read.
**Files changed**:
- `skills/atlas-stock-decisions/SKILL.md` (new) — workspace-isolated worker: bootstrap the dashboard venv, `atlas-dash doctor`, read-only `atlas-dash decision-board --json`, ≤200-word digest (stance changes, flagged holdings, buy candidates, headlines, data caveats). Never `--save`, commits, pushes or suggests orders. Byte-identical to atlas `integrations/ai-server/skills/atlas-stock-decisions/`.
- `.context/SKILLS_REGISTRY.md`, `.context/org/divisions/atlas/CHARTER.md` — one row each.
- `scripts/seed-schedules.sh` — `atlas-stock-decisions` weekdays 12:30 UTC with `{"project_slug":"atlas"}`.
- `tests/test_atlas_skills.py` — added to `STAGED` (staging-copy identity) + a pin that the body stays read-only.
**Why**: the board is deterministic and already on the web page; the owner reads Telegram before the open, so the digest goes where the daily brief goes, 30 minutes after it.
**Depends on**: the atlas PR (migration 0064) being merged and redeployed (`/task redeploy atlas`); before that the CLI reports a missing table and the skill says so in one line.

## 2026-12-04 — `props-quant-review`: no runner marker line after the verdict; all three drill markers

**Agent task**: sportsbetting promotion-path final-review fix wave (I3 and minor 4; the controller's Task 7 drill-marker ruling of 2026-12-04 21:12).
**Files changed**:
- `skills/props-quant-review/SKILL.md` — "Final message" and Gotchas now say to write no `TASK_COMPLETE:`, `TASK_QUESTION:` or other marker line (the runner's task-events paragraph in `src/runner/session.py` does not apply) and that the json block is the last thing written. A drill is recognised by any of its three markers (a `drill-` id, `candidate.json` `"change_kind": "drill"`, `index.json` `"drill": true`), and its first line starts `DRILL (nothing will change): `.
- `tests/test_props_quant_review_skill.py` (+2) — pins the no-marker sentence in "Final message" and Gotchas, and the three drill markers plus the DRILL first line.

**Why**: the runner tells every non-chat session to put `TASK_COMPLETE:` in its FINAL message; the project's parser (ruling C) refuses a json block that is not the last content, so a reviewer obeying the runner would be "no verdict" on every attempt (two sessions per candidate, then `review_failed`): the path would never promote while looking healthy. The drill text named a field the pack does not carry as the only marker.

**Side effects**: none on code; the two-repo contract strings are unchanged. Confirm the no-marker ending on the post-deploy drill.

## 2026-12-04 — `props-quant-review`: the props promotion path's independent read-only validator

**Agent task**: sportsbetting promotion-path plan (`docs/superpowers/plans/2026-12-04-promotion-path.md` in the sportsbetting repo), Task 7: the ai-server half, per spec §7.11.
**Files changed**:
- `skills/props-quant-review/SKILL.md` (new) — Opus 5 / high, `acceptEdits`, Read/Glob/Grep only, isolation `none`, 40 turns, worker / delivery / read-only, tags `[sportsbetting, review]`, no schedule row. Parses `props-quant-review candidate=<id>` or `props-quant-review monthly=<YYYY-MM>` from the job description, reads `index.json` and only the files it lists under `volumes/sportsbetting/promotions/<id>/evidence/` (monthly: `.../monthly-<YYYY-MM>/evidence/`), and ends its final message with one fenced json verdict as the last thing in it.
- `tests/test_props_quant_review_skill.py` (new, 3) — the contract test: the frontmatter, and the two description forms, both verdict schemas, both pack paths and both worked examples (fences included) verbatim in the body; no write tool, no dispatch tag, no `enqueue_job`.
- `.context/SKILLS_REGISTRY.md` — row after `pickem-chart-check`.
- `.context/org/divisions/delivery/CHARTER.md` — roster row and a Standards sentence naming it the props project's reviewer.

**Why**: the project triggers the review through the gateway job API and parses the verdict from `job.result.summary` (every text block joined), so the description grammar, the pack paths, the schemas and the final-message shape are a two-repo contract. The plan's "Shared contract" section is the single source of the exact text; this repo's test pins its side, the project's verdict parser and fixture pin the other.

**Side effects**: none on code. The skill is inert until the project sends `kind: props-quant-review`; a job of that kind before this deploy fails as an ordinary miss (plan ruling J: deploy this first). Changing any pinned string here breaks the project's parser unless both repos change together.

**Gotchas discovered**: `test_body_states_the_two_repo_contract_verbatim` matches on the raw body, so a pinned phrase (for example "does not apply to you") must not wrap across a line break.

## 2026-10-29 — E2: `DEFAULT_REQUIRED_TOOLS`; `AskUserQuestion` leaves the default tool list

**Agent task**: Observability Phase 1 Tier B E2 (recut plan; design of record P0 plan Task 10).
**Files changed**: `src/registry/skills.py` — `DEFAULT_REQUIRED_TOOLS: tuple[str, ...] = ("Read", "Write", "Edit", "Bash", "Glob", "Grep", "WebSearch", "WebFetch")` above `SkillConfig`; the dataclass default (`default_factory=lambda: list(DEFAULT_REQUIRED_TOOLS)`) and the loader fallback both read it. `tests/test_default_tools.py` (6).
**Why**: spec §3/§9 — nothing consumes `AskUserQuestion` headless, so a session that calls it hangs in `running` (TROUBLESHOOTING "Root cause #5"). Three copies of the eight-plus-one list were one definition waiting to drift.
**Side effects**: a skill with no `required_tools:` line, and the generic no-skill task, no longer get `AskUserQuestion`; the 7 skills that declare it explicitly (incl. the protected `skills/new-skill/SKILL.md`) are untouched — whether they should keep it is an owner question, not this task. Subagents of skills without `required_tools` lose it too (`runner/agents.py` reads `cfg.required_tools`) — intended.

## 2026-10-21 — D1: `Manifest.env_required` is READ (was ignored since the loader was born)

**Agent task**: Observability Phase 1 re-cut plan D1 (P0 plan Task 21 Step 3).
**Files changed**: `src/registry/manifest.py` — `Manifest.env_required: list[str]` (default `[]`), populated by `from_dict` through the new pure `coerce_env_names` (str-coerced like `Delivery.env_files`; a bare string is one name; `None`/junk → `[]`), shared with `runner.main.schedule_env_required` for `job_payload.env_required`; the module and `from_dict` docstrings no longer list `env_required` among the ignored keys. `tests/test_manifest.py` — `test_env_required_is_read`, the loader-tolerance comment updated. `.context/modules/registry/CONTEXT.md` — the field and its consumer.
**Why**: the scheduler's `provisioning_gap` pre-check (`runner.main`, D1) consumes it; nothing could pre-check on a field the loader dropped.
**Side effects**: adding a name to a project's `env_required` can now DEFER that project's schedule rows until the key is in its canonical `.env` (INV-3 names exempt). Still no validation and still fail-open — a bad entry must not make a manifest unloadable, or the project's deploy path goes down with it.
**Gotchas discovered**: the live atlas manifest declares `ANTHROPIC_API_KEY` (absent from its `.env` by design) — the runner's `PROVISIONING_EXEMPT` is what makes reading this field safe.

## 2026-10-21 — T9: docs, registries, runbook (no code change)

**Agent task**: cross-vendor writer slice T9 (`docs/superpowers/plans/2026-10-21-cross-vendor-writer-slice.md` §5). No file under
`src/registry/` changed; `.context/modules/registry/CONTEXT.md` was already
current from T1 and is unchanged. Cross-references added elsewhere:
- `.context/INDEX.md` "Additions 2026-10-21" — the "add, alias or retire a
  model id / provider" row from T1 now sits beside a block that says where
  the executor, dispatch, gate and lane pause live.
- `docs/TROUBLESHOOTING.md` `provider_refused` symptom — one table row per
  `ProviderRefused` reason the registry raises (`empty model id`, `unknown
  provider`, `unknown model … for provider`, `provider … is not enabled`),
  with the bare-id gotcha spelled out (`gpt-6-luna` is `anthropic/gpt-6-luna`
  and unknown; write `codex/gpt-6-luna`).

## 2026-10-21 — T1: models registry and provider-qualified ids

**Agent task**: cross-vendor writer slice T1
(`docs/superpowers/plans/2026-10-21-cross-vendor-writer-slice.md` §5; old
spec §2.5).
**Files changed**:
- `models.yml` (repo root, new) — the one list of providers, model ids,
  labels, aliases and context windows: the six Anthropic ids the gateway
  alias table carried after T0 (same aliases, same targets), plus codex
  `gpt-6-luna` / `gpt-6-sol` / `gpt-6-astra` (chatgpt-openai.md §1). Data,
  not a restraint — listing a provider enables nothing.
- `src/registry/models.py` (new) — `Registry.load(path)` / `from_dict`
  (shape-validated; `RegistryError` at import on a bad file),
  `split_model_ref(raw)` (pure, TOTAL `[provider/]model_id` split, bare →
  `anthropic/`; never raises — review fix: `a/b/c` → `("a", "b/c")` and
  `resolve()` refuses the remainder, so `SkillConfig.provider` cannot blow
  up at load on a malformed frontmatter), `resolve(raw) -> ModelRef` (alias resolution; raises
  `ProviderRefused` on empty / malformed / unknown provider / unknown
  model — C12 fail-closed, never a default), `resolve_enabled(raw)` (plus
  `settings.router_providers_enabled`), `alias_table()`,
  `context_windows()`, `list_models(provider)`, `providers()`,
  `VALID_MODELS` (bare ids across providers), `enabled_providers()`.
  `ModelRef.canonical` is bare for Anthropic and `provider/model_id`
  otherwise, so every existing payload / frontmatter / `resolved_model`
  string is unchanged.
- `src/registry/skills.py` — `SkillConfig.provider` / `.model_id` derived
  properties (pure split, no lookup, so `load()`/`list_all()` never fail on
  an unknown provider — the job fails). `model` stays the raw string.
**Consumers moved onto the registry**: `gateway.telegram_bot._MODEL_ALIASES`,
`gateway.web` (POST `/api/jobs` validation + dashboard dropdown),
`runner.session` (`_resolve_model`, `_MODEL_BUDGETS`),
`tests/test_skill_contracts.py` (`VALID_MODELS`).
**Tests**: `tests/test_models_registry.py` (parse table, aliases, every
refusal, all 72 frontmatters + 31 escalation targets resolve,
`VALID_MODELS` == today's set ∪ codex ids, yml shape rules, settings
defaults, session precedence + refusals, main handler, web 4xx + dropdown).

## 2026-10-21 — T0 review fix: `load`/`list_all` accept an explicit `skills_dir`

**Agent task**: cross-vendor writer slice T0, reviewer finding (major) on
`tests/test_skill_contracts.py`.
**Files changed**:
- `src/registry/skills.py` — `load(name, skills_dir=None)` and
  `list_all(skills_dir=None)`. Default is still `settings.skills_dir`, so
  every runtime caller (`session`, `agents`, `main`, `llm_router`) is
  unchanged. When a dir is passed, `context_files` are validated relative to
  that dir's parent instead of `settings.server_root`.
**Why**: the dev checkout's `.env` points `SERVER_ROOT` at the production
tree, so `test_skill_contracts` was validating prod's skills against the dev
alias table and went red on every dev-branch frontmatter change until deploy
(T0 hit this with `project-update-poll`'s Haiku → Sonnet move). The test now
calls `list_all(<repo>/skills)` and asserts the checked-out tree.
**Tests**: `tests/test_skill_contracts.py` (reads the repo tree),
`tests/test_agents.py`, `tests/test_registry_failclosed.py` unchanged and green.

## 2026-09-13 — atlas-firm-rollup: preload .context/PROJECT_PROTOCOL.md (review-and-improve proposal 2b51e8b1)

**Agent task**: apply the `review-and-improve` context-files proposal
`2b51e8b1-c6d7-43d6-8e75-aecd6fb1e7d2` from job `6cdb9de7`.

**Files changed**:
- `skills/atlas-firm-rollup/SKILL.md` — appended `.context/PROJECT_PROTOCOL.md`
  to `context_files`. Rationale: file was Read on 6 of 8 runs (75%) in the
  last 30 days. Preloading eliminates one Read tool call per run and aligns
  the frontmatter with sibling atlas project-workspace skills
  (`atlas-swing-trade`, `atlas-trader-paper`) that already carry the same
  preload after the 2026-09-10 sweep.

**Why**: closes the review-and-improve loop for the third and final
atlas project-workspace skill (`atlas-firm-rollup`) — same pattern as the
2026-09-10 sweep for its two siblings. `context_files` preloads content the
session was already going to Read — same file, one turn earlier, no
behavior change.

**Side effects**: none. `.context/PROJECT_PROTOCOL.md` exists at
`settings.server_root` (validator `registry/skills.py:109-115` and lint
`scripts/lint_docs.py` both pass).

**Gotchas discovered**: none — standard proposal-application pattern from
the 2026-09-10 entry.

## 2026-09-10 — three atlas skill frontmatter tweaks (review-and-improve proposals from job ec792bc4)

**Agent task**: apply three `review-and-improve` proposals from the
idle-queue retrospective (2026-09-10, 30d window). All are small SKILL.md
frontmatter edits — no source code, no tests.

**Files changed**:
- `skills/atlas-value-monitor/SKILL.md` — raised `max_turns` 30 → 50 per
  proposal `a0792164-94bb-40ae-bfb7-744577f53026`. Rationale: 2 of 8 runs
  in the last 30 days (25%) hit `error_max_turns` at the current ceiling;
  the previous 20→30 bump on 2026-09-08 was re-hit the next day (job
  `b1f8cf18`, 2026-09-09 14:10). Successful runs complete in 60–150 s with
  fewer turns; busy days with expiries/assignments consume more. This
  raises the ceiling one more step without changing behavior.
- `skills/atlas-swing-trade/SKILL.md` — appended `.context/PROJECT_PROTOCOL.md`
  to `context_files` per proposal `bf94e0cb-0b77-44da-865d-b5cc533cbc2e`.
  Rationale: file was Read on 7 of 9 runs (78%). Preloading eliminates one
  Read tool call per run.
- `skills/atlas-trader-paper/SKILL.md` — appended `.context/PROJECT_PROTOCOL.md`
  to `context_files` per proposal `b5b252f7-9c15-439b-8ea4-5edeb2158141`.
  Rationale: file was Read on 6 of 11 runs (55%). Same pattern as
  atlas-swing-trade.

**Why**: closes the review-and-improve loop for three highest-signal
proposals from the retrospective. `context_files` preloads content the
session was already going to Read — same file, one turn earlier, no
behavior change. The `max_turns` bump is defense-in-depth against a
recurrent ceiling hit.

**Side effects**: none. `.context/PROJECT_PROTOCOL.md` exists at
`settings.server_root` (validator `registry/skills.py` and lint
`scripts/lint_docs.py:check_context_files_exist` both pass). The
`max_turns` raise is a ceiling change (no new authority, no new tools).

**Gotchas discovered**: none — this is the standard proposal-application
pattern established by the 2026-08-31 entry (atlas-report + ops-manager
context_files preload).

## 2026-09-08 — atlas-value-monitor: inline bootstrap + max_turns 20→30

**Files created**: none
**Files changed**:
- `skills/atlas-value-monitor/SKILL.md` — replaced step 1 body ("as in
  atlas-value-theses, incl. sitecustomize script") with the actual bootstrap
  commands inline (matches atlas-value-theses lines 26–28); raised
  `max_turns` from 20 → 30.

**Why**: audit `c2a04f63` (2026-09-08) burned all 20 turns hunting for the
bootstrap details across the workspace (tradingcore, tradier.py, weekly.py,
config, grep for "sitecustomize") and hit `error_max_turns` mid-hunt without
ever running pytest or `value.monitor`. Cross-skill reference is unfollowable
— `skills/` live outside the workspace clone, so the session literally can't
Read the file being cited. Inlining the commands removes the exploratory
work; the max_turns bump adds ~10 turns of headroom on top so the historically
tight-but-passing trajectory (bootstrap ~5 tool calls + pytest + monitor + env
poking = ~25 turns) has slack against the same recurrence.

**Side effects**: none. Skill body is self-contained now; the frontmatter
change is a ceiling raise (no new authority, no new tools). No runtime code
touched — the registry just re-parses the file on skill reload.

**Gotchas discovered**: same pattern as `_writeback` / `_learning_apply`
(TROUBLESHOOTING.md) — tight `max_turns` + a prompt that forces exploratory
work = intermittent `error_max_turns`. The fix is the prompt; the budget
bump is defense-in-depth. Cross-skill references ("do X like skill Y") are
particularly toxic: skills live outside the workspace clone so the session
can't actually resolve the reference.

## 2026-08-31 — atlas-report + ops-manager: pre-load `.context/SYSTEM.md` (review-and-improve proposals)

**Agent task**: implement two `review-and-improve` proposals adding
`context_files` to the highest-usage skill without any (atlas-report, 95
runs/30d) and to ops-manager (5/5 runs already re-Read SYSTEM.md).

**Files changed**:
- `skills/atlas-report/SKILL.md` — added `context_files: [".context/SYSTEM.md"]`
  (skill previously had none; 78%+ of runs Read SYSTEM.md per proposal
  `f6c24f53-4520-4dbb-95b4-c4a7c03a92c1`, subsumes older `fd162b91-4177-4f1f-a8b2-fae52d69bbd2`).
- `skills/ops-manager/SKILL.md` — appended `.context/SYSTEM.md` to the
  existing list (`CHARTER.md`, `MISSION.md`) per proposal
  `bfa0367e-6561-45ea-817f-3189236b84ae`.

**Why**: `context_files` are pre-loaded into the server directive so the
session skips a Read tool call it would otherwise make on nearly every
invocation. Zero behavior change — same file read, one turn earlier.

**Side effects**: none. The runtime validator (`registry/skills.py`) and
lint (`scripts/lint_docs.py check_context_files_exist`) both accept the
new paths — `.context/SYSTEM.md` is present in every checkout.

**Held back (recorded for follow-up)**: proposal `f6c24f53` also lists
`projects/atlas/dashboard/experts_charters/equity_analyst.md` and
`projects/atlas/dashboard/experts_knowledge/equity_analyst.md` (76% hit
rate each). Those files live in the atlas project (gitignored under
`projects/*/`), so they exist in production but NOT in server workspace
clones — declaring them would fail `check_context_files_exist` in the
workspace/dev repo even though the runtime would find them. That's a
separate fix (teach the lint to skip paths under gitignored project
subdirs) and is left as a follow-up.

**Gotchas discovered**: `check_context_files_exist` uses `REPO_ROOT / cf`
(the repo where lint runs); `test_context_files_exist` in
`tests/test_skill_contracts.py` uses `settings.server_root / cf` (the
production install path). For paths at `.context/`, `skills/`, `src/` they
agree; for paths under `projects/<slug>/` they diverge because projects
are gitignored — pull-only, deploy-time-hydrated clones.

## 2026-08-31 — skills loader fails closed on corrupt frontmatter (EVALUATION_2026-08-30 F1.6)

**Files changed**: `src/registry/skills.py`, `tests/test_registry_failclosed.py`.

- `_parse_frontmatter` raises `SkillFrontmatterError` on YAML errors or a
  non-mapping frontmatter block instead of returning `{}` (which made the
  skill run on registry defaults: full default toolset, acceptEdits,
  isolation none, default model). `load()` propagates it; `list_all()`
  logs ERROR and skips the corrupt skill so registry generation survives.
- Public interface change: callers of `load()` must expect
  `SkillFrontmatterError` (session maps it to a terminal job failure).

## 2026-08-10 — Delivery.env_files: gitignored secrets for workspace clones

**Files changed**: `src/registry/manifest.py`, `tests/test_manifest.py`.

**Why**: workspace clones don't carry gitignored files, so owner-provisioned
credentials (atlas's Alpaca keys in `.env`) never reached sessions. Projects
now declare `delivery.env_files: [".env"]` and the runner copies them in
(`runner/workspaces.provision_env_files` — see runner CHANGELOG same date).

**Schema**: `Delivery.env_files: list[str]`, default empty (fully
back-compat). `validate` rejects absolute/`~`-relative/`..`-traversing and
whitespace-wrapped entries so a manifest can never pull arbitrary host files
into a session-readable workspace.

**Verify**: `pipenv run pytest tests/test_manifest.py` (7 new tests).

## 2026-07-28 — Management-hierarchy taxonomy fields on SkillConfig

**Files changed**: `src/registry/skills.py` — `SkillConfig` gains `role`
(worker|manager|ceo|connector), `division`, and `privilege_class` (read-only|
content|guarded-writer|prod-operator|break-glass), parsed from frontmatter.
`scripts/lint_docs.py` — `check_org_charters()` (11th check): every skill is
claimed by exactly one `.context/org/divisions/<div>/CHARTER.md`.

**Why**: the self-managing agent hierarchy (`.context/org/`, design doc
`docs/superpowers/plans/2026-07-28-management-hierarchy.md`). Division CHARTER.md
is the enforced source of truth for which department owns each agent; the
frontmatter fields are the per-skill declaration.

**Side effects**: none at runtime yet — the fields are declarative; the manager
agents (`system-manager`, `ops-manager`) consume the charters, not these fields.

## 2026-07-27 — Delivery contract in manifest.yml (project segregation Phase A)

**Files changed**: `src/registry/manifest.py` — new `Delivery` / `DeployPolicy`
/ `DeployGate` dataclasses + enums (topology, runtime_clone, autonomy, gate
kinds); `Manifest.delivery` field; `Manifest.from_dict` classmethod that
FILTERS unknown top-level keys instead of passing them to `__init__`.
`scripts/lint_docs.py` — `check_delivery_contracts()` (10th check).
`tests/test_manifest.py` (new, 15), `tests/test_doc_lint.py` (+1).

**Why**: project delivery was prose-only (atlas's single-writer rule lived in
its CLAUDE.md; `app-patch` STEP 0 asked an LLM to notice it). The delivery
block is the machine-readable contract the runner will enforce structurally
(Phase B). See `docs/superpowers/plans/2026-07-27-project-delivery-segregation.md`.

**Bug fixed**: the Python `Manifest.load` TypeError'd on every live manifest
(they carry `mission`/`platforms`/`services`/… keys the dataclass didn't
accept) and `load_all` only caught `ManifestError`, so the whole Python loader
was dead — only the yq-based shell tooling worked. Now tolerant.

**Side effects**: none at runtime yet — a manifest with no `delivery` block
derives the legacy in-place default, so enforcement is opt-in per project.

**Gotchas discovered**: `load_all` must also catch `TypeError`/`YAMLError`,
not just `ManifestError`, or one malformed manifest aborts the whole registry.

## 2026-07-27 — `description` + `subagents` frontmatter fields

**Files changed**: `src/registry/skills.py` — `SkillConfig.description`
(parsed from frontmatter; consumed by the LLM router catalog and by
`runner.agents` as the subagent card) and `SkillConfig.subagents`
(list of skill names to expose as in-session SDK subagents via
`ClaudeAgentOptions(agents=...)`). Isolation comment updated: valid tiers
are `none | workspace | host`; retired `container` parses → workspace.

**Why**: SDK-native agent authoring (docs/SDK_MIGRATION_2026-07-27.md) —
skills stay the single source of truth and now compile into SDK
AgentDefinitions instead of only being system-prompt bodies.

**Side effects**: `runner.llm_router` no longer re-parses SKILL.md YAML for
descriptions (uses the registry field).

## 2026-07-12 — P1: `isolation` frontmatter field

**Files changed**: `src/registry/skills.py` — `SkillConfig.isolation`
(default `"none"`; valid: `none | workspace | container | host`), parsed from
SKILL.md frontmatter. Consumed by `runner.workspaces.resolve_isolation`.

**Why**: skills declare their own isolation tier the same way they declare
model/effort — the frontmatter is the machine contract.

## 2026-04-18 — Seeded skills/ subdirectory per Rec 3 (§ 7 Seed module skills/ dirs)

**Change**: This module now has `.context/modules/registry/skills/` containing stub `GOTCHAS.md`, `PATTERNS.md`, and `DEBUG.md` files. Stubs were created via `scripts/seed-module-skills.sh`; no source code modified.

**Why**: PROTOCOL.md directs sessions to append learnings to these files, but four of five modules had no skills/ directory at all, discouraging write-backs. Creating the directories with format-header stubs removes the friction and gives future sessions a template to append to. See `docs/EVALUATION_2026-04-18.md` § 7 Rec 3.

**Side effects**: None on module behavior. New lint check `check_module_skills_dirs` in `scripts/lint_docs.py` verifies these files continue to exist.


## 2026-04-18 — Add context_files field to SkillConfig

**Files changed**: `src/registry/skills.py` — Added `context_files: list[str]` field to SkillConfig, parsed from SKILL.md frontmatter. Skills can declare which documentation files their sessions should read first, reducing token waste.

## 2026-04-16 — Initial bootstrap (Phase 1)

**Agent task**: Create registry loaders from scratch.

**Files created**:
- `src/registry/skills.py` — SKILL.md frontmatter parser
- `src/registry/manifest.py` — project manifest.yml loader + validator

**Why**: Skills and manifests are the two pieces of declarative configuration
the runner and the registration script read at runtime. Parsers live here so
multiple callers can share them.

**Side effects**: None — new module.

**Gotchas discovered**:
- Frontmatter parsing is tolerant: missing frontmatter, malformed YAML, or
  missing fields all fall through to defaults rather than raising. This keeps
  the system running even when a skill author writes an imperfect SKILL.md.

## 2026-12-05 — props-quant-review: veto on a failing clause

- Added the veto rule "any gate clause fails in either report" (code-review LGTM note before merge).
- Gotchas discovered: none
