---
id: plan-2026-12-02-project-desk-phase1
type: plan
status: accepted
date: 2026-12-02
supersedes: []
superseded_by: null
summary: >-
  Phase 1 ("See") of the Project Desk: migration 009 and the desk ledger, the
  desk config, a free once-a-minute tick (commit collector, per-request check
  note, one daily standup wake per active desk), the desk MCP tools and the
  read-only `pm` skill (intake, respond, standup), the `/api/desk` routes and
  the build-less web app (Home, Project, Item, Job). Phases 2 and 3 get their
  own plans.
---

# Project Desk — Phase 1 ("See") Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner opens the dashboard hostname and sees a "Needs you" inbox and one board per project, populated by a project-manager agent per desk, and can type a question or a request to that manager.

**Architecture:** Postgres ledger (`desk_*` tables) written only through `src/desk/store.py`. A no-model loop in the runner (`src/desk/tick.py`) collects commits, writes each open request's check note and wakes a PM job at most once a day per active desk. PMs are ordinary jobs of kind `pm` (read-only, workspace clone) that read and write the ledger through an in-process MCP server scoped to their desk. The web process serves `/api/desk/*` and static files from `desk_app/`; it reads and writes Postgres and enqueues PM jobs, nothing else.

**Tech Stack:** Python 3.12, SQLAlchemy 2 async + asyncpg, Alembic, FastAPI, Redis, claude-agent-sdk 0.1.x (`create_sdk_mcp_server`), PyYAML; browser side is plain ES modules and CSS, no build step, no CDN, no new Python dependency.

**Spec:** `docs/superpowers/specs/2026-12-02-project-desk-design.md` (accepted 2026-12-02). Section numbers below refer to it.

## Global Constraints

- Work only in the worktree `~/Documents/repos/ai-server/.worktrees/desk`, branch `desk/project-office`. Never run `alembic` against the dev `.env` DSN (it is the production database).
- Subscription auth only; never set `ANTHROPIC_API_KEY` (INV-3). No new vendor spend.
- Do not edit: `src/runner/guards.py`, `scripts/lint_docs.py`, `MISSION.md`, `.context/PROTOCOL.md`, `.context/org/ORG.md`, `.env`, `.claude/settings*.json`, `scripts/install-dev-hooks.sh`, `skills/{server-patch,server-deploy,new-skill}/SKILL.md`. In `src/gateway/web.py` no added or removed line may contain `_check_auth`, `HTTPBasic`, `web_auth_token` or `WEB_AUTH_TOKEN`.
- `pm` is `privilege_class: read-only`, `permission_mode: acceptEdits`, `isolation: workspace`, `role: manager`, Claude only (§3.2, §5.5).
- Migration 009 is additive only: new tables, no change to an existing table (§5.3).
- Tests never touch a live service: `tests/conftest.py` dead-ends both DSNs. Database round-trips are opt-in (`AI_SERVER_RUN_DB_TESTS=1`) against a throwaway database.
- The deploy gate stays green at every commit: `pytest`, `scripts/lint_docs.py`, `scripts/lib.py check`. Run them with `POSTGRES_DSN='postgresql+asyncpg://x@127.0.0.1:1/x' REDIS_URL='redis://127.0.0.1:1/0'` because the worktree has no `.env`.
- Every commit that touches `src/` also touches a `CHANGELOG.md` (pre-commit hook). Commit messages end with `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`.
- Stdlib loggers take `%`-style arguments only (lint check 13).
- Money figures shown anywhere are "list-equivalent", never "spent" or "billed".
- The app never inserts ledger text as HTML: `textContent` only.
- Budget defaults (§10.9): weekly overhead $40, system wakes 6 per desk per day. Kill switch `DESK_ENABLED=0`: tick does nothing, API is read-only.

## Review Focus

1. **The ledger is missing or the tick throws** (code deployed before the migration ran; Postgres blip). The runner must stay up and other jobs keep running; the API answers 503 with a plain sentence; the tick logs and retries next minute. → Task 9 `test_loop_survives_a_failing_tick`, Task 10 `test_home_503_when_ledger_missing`.
2. **An owner message arrives while a PM job is queued, running, or was lost** (quota pause, crash). Exactly one queued `pm` job per desk; an unanswered message is re-woken at most 3 times, then a visible system message says so. → Task 6 `test_owner_message_enqueues_once`, Task 9 `test_unanswered_message_rewake_caps_at_three`.
3. **A PM passes an id from another desk, an unknown status, or a 200 KB body.** The tool refuses with a sentence the model can act on; nothing is written. → Task 7 `test_tools_refuse_cross_desk_item`, `test_tools_clip_and_validate`.
4. **Ledger text contains markup or a path escape** (`<img onerror>` in a title; `GET /desk/../../.env`). Text renders as text; the file route serves only files inside `desk_app/`. → Task 10 `test_static_route_refuses_traversal`, Task 11 `test_no_innerhtml_in_app`.
5. **A source repo is unreadable, not a git checkout, or huge** (macOS privacy block on `~/Documents`, 10,000 commits, bytes that are not UTF-8). That repo is skipped with one ledger event; the other desks still collect; the tick is not blocked longer than the 20 s timeout. → Task 5 `test_collect_skips_unreadable_repo`, `test_parse_git_log_tolerates_bad_bytes`.

## File Structure

| Path | Responsibility |
|---|---|
| `alembic/versions/009_project_desk.py` | The eight `desk_*` tables |
| `src/models.py` (modify) | ORM classes for those tables |
| `desk.yml` | Desks, their projects, repos, sources, PM names and voices, seed cards |
| `src/desk/config.py` | Load and validate `desk.yml` |
| `src/desk/rules.py` | Pure rules: vocabularies, validation, check-note wording, sorting, trailer parsing, budget arithmetic |
| `src/desk/store.py` | Every SQL statement against `desk_*` and the few reads of `jobs` |
| `src/desk/collector.py` | `git log` → `desk_commits` |
| `src/desk/actions.py` | Things the owner or the tick does: hire, enqueue a PM, post a message, act on a card |
| `src/desk/tools.py` | The PM's tool handlers (validation + store calls), SDK-free |
| `src/runner/mcp_desk.py` | Thin SDK adapter exposing `tools.py` as the `desk` MCP server |
| `src/desk/tick.py` | The loop and `tick_once` |
| `src/desk/views.py` | Pure shaping of rows into the JSON the app reads |
| `src/gateway/desk_api.py` | `/api/desk/*`, `/desk`, `/desk/{path}`, `/classic` |
| `desk_app/` | `index.html`, `styles.css`, `app.js`, `api.js`, `ui.js`, `views/{home,project,item,job}.js` |
| `skills/pm/SKILL.md` | The PM skill: intake, respond, standup |
| `.context/org/divisions/project-office/CHARTER.md` | Division charter claiming `pm` |
| `.context/modules/desk/` | `CONTEXT.md`, `CHANGELOG.md`, `skills/{GOTCHAS,PATTERNS,DEBUG}.md` |

Shared names used across tasks:

```python
DESK_KINDS = ("pm",)                      # job kinds counted as desk overhead (Phase 2 adds more)
ITEM_KINDS = ("request", "workstream", "owner_action", "proposal")
ITEM_STATUSES = {                          # allowed status per kind
    "request":      ("open", "planned", "working", "verifying", "delivered", "closed",
                     "blocked", "needs_owner", "cancelled"),
    "workstream":   ("working", "blocked", "closed", "cancelled"),
    "owner_action": ("open", "done", "dismissed"),
    "proposal":     ("open", "approved", "dismissed"),
}
TERMINAL_STATUSES = ("closed", "cancelled", "done", "dismissed", "approved")
BLOCKED_ON = ("owner", "worker", "evaluation", "capability", "access", "quota", "external")
SEVERITIES = ("low", "normal", "high")
PM_MODES = ("intake", "respond", "standup")           # Phase 2 adds review, Phase 3 retro
MESSAGE_AUTHORS = ("owner", "pm", "system")
```

Job payload for every desk job: `{"project_slug": <primary slug, omitted when the desk has none>, "desk": {"role": "pm", "desk_id": "<id>", "mode": "<mode>"}}`, `created_by="desk"`, `kind="pm"`.

---

### Task 1: Ledger schema

**Files:**
- Create: `alembic/versions/009_project_desk.py`
- Modify: `src/models.py` (append classes), `alembic/applied_history.txt` (append `009`), `tests/test_migrations.py` (chain length ≥ 9, SQLite round-trip of 009)
- Docs: `.context/modules/db/CHANGELOG.md`, `.context/SYSTEM.md` (`src/models.py` row lists the new classes)

**Interfaces — Produces** (ORM classes in `src.models`; every `id` is `UUID` default `uuid.uuid4`; every `*_at` is `DateTime(timezone=True)`; JSON columns use the portable `JSON` type like `Job.payload`):

| Class / table | Columns (type, null, default) |
|---|---|
| `DeskManager` / `desk_managers` | `desk_id` S32; `name` S48; `persona` Text; `generation` Int =1; `model` S64 null; `status` S16 ='active' (`active\|paused\|fired`); `brief` Text null; `playbook` Text null; `hired_at` =now; `fired_at` null; `fire_reason` Text null; `last_intake_at`, `last_standup_at`, `last_retro_at` null; `failed_streak` SmallInt =0 |
| `DeskItem` / `desk_items` | `desk_id` S32 idx; `kind` S16; `title` S200; `body` Text null; `status` S16 idx; `blocked_on` S16 null; `blocked_reason` Text null; `acceptance` JSON null; `plan` JSON null; `steps` JSON null; `question` Text null; `answer` Text null; `why` Text null; `unblocks` Text null; `effort` S32 null; `severity` S8 ='normal'; `source` S16 ='pm'; `source_ref` S255 null; `parent_id` UUID null FK `desk_items.id` SET NULL; `check_note` Text null; `checked_at` null; `unproductive_wakes` SmallInt =0; `next_wake_at` null; `snoozed_until` null; `as_of` =now; `created_by` S48 ='pm'; `created_at` =now; `updated_at` =now; `closed_at` null |
| `DeskWorkOrder` / `desk_work_orders` | `item_id` UUID FK `desk_items.id` CASCADE idx; `desk_id` S32; `kind` S64; `lane` S16 ='claude'; `title` S200; `brief` Text; `acceptance` JSON null; `evaluator` S64 null; `eval_focus` S16 null; `status` S16 ='queued' idx; `round` SmallInt =1; `max_rounds` SmallInt =2; `job_id` UUID null; `eval_job_id` UUID null; `job_ids` JSON null; `verdict` S16 null; `findings` JSON null; `evidence` JSON null; `depends_on` JSON null; `cost_usd_list` Numeric(10,4) null; `created_at`, `updated_at` =now; `finished_at` null |
| `DeskDelivery` / `desk_deliveries` | `desk_id` S32 idx; `item_id` UUID null FK SET NULL; `what` Text; `why` Text; `why_source` S255; `evidence` JSON null; `lanes` JSON null; `source` S16 (`request\|loop\|session`); `live` Bool null; `cost_usd_list` Numeric(10,4) null; `feedback` SmallInt null; `feedback_note` Text null; `feedback_at` null; `dedupe_key` S96 null; `delivered_at`; `created_at` =now |
| `DeskMessage` / `desk_messages` | `desk_id` S32 idx; `author` S8; `manager_id` UUID null; `body` Text; `item_id` UUID null; `job_id` UUID null; `answered_at` null; `wake_attempts` SmallInt =0; `created_at` =now idx |
| `DeskLesson` / `desk_lessons` | `desk_id` S32 idx; `manager_id` UUID null; `text` Text; `trigger` S24; `pinned` Bool =false; `item_id` UUID null; `created_at` =now |
| `DeskCommit` / `desk_commits` | `desk_id` S32 idx; `repo` S64; `sha` S40; `author` S120 null; `subject` Text; `body` Text null; `committed_at` idx; `job_id` UUID null; `order_id` UUID null; `created_at` =now |
| `DeskEvent` / `desk_events` | `desk_id` S32 null idx; `actor` S48; `event` S48; `item_id`, `order_id`, `job_id` UUID null; `data` JSON null; `created_at` =now idx |

Indexes and constraints created by 009 (names exact):
- `uq_desk_managers_current` unique on `desk_managers(desk_id)` where `status IN ('active','paused')` (`postgresql_where` and `sqlite_where`)
- `uq_desk_items_open_source` unique on `desk_items(desk_id, source_ref)` where `source_ref IS NOT NULL AND status NOT IN ('closed','cancelled','done','dismissed','approved')`
- `uq_desk_deliveries_dedupe` unique on `desk_deliveries(desk_id, dedupe_key)` where `dedupe_key IS NOT NULL`
- `uq_desk_commits_repo_sha` unique on `desk_commits(repo, sha)`
- `ix_desk_messages_unanswered` on `desk_messages(desk_id, created_at)` where `author = 'owner' AND answered_at IS NULL`

- [ ] **Step 1: Write the failing tests** in `tests/test_migrations.py`: change the chain floor to `>= 9`; add `test_009_round_trips_on_sqlite` using the file's existing layer-1b helper (`_migration_module("009")` driven through `Operations.context` on a sync SQLite engine): after `upgrade()` the eight table names exist and `desk_items` has columns `check_note`, `source_ref`, `snoozed_until`; after `downgrade()` none of the eight exists. Add `tests/test_desk_models.py::test_models_match_migration_tables`: the set of `Base.metadata.tables` names starting with `desk_` equals the eight names, and for each the ORM column-name set equals the migration's column-name set (build the migration's tables on SQLite and reflect them).
- [ ] **Step 2: Run** `pytest tests/test_migrations.py tests/test_desk_models.py -q` — expect FAIL (no revision 009, no models).
- [ ] **Step 3: Write `009_project_desk.py`** (`revision="009"`, `down_revision="008"`), style of 008: `op.create_table` per table, `server_default` for every non-null default (`sa.func.now()` for timestamps), `JSONB().with_variant(sa.JSON(), "sqlite")` for JSON columns; `downgrade()` drops indexes then tables in reverse order. Docstring states the rollback rule from 008.
- [ ] **Step 4: Append the eight classes to `src/models.py`** and extend the module docstring's table list. Append `009` to `alembic/applied_history.txt`.
- [ ] **Step 5: Run** the two test files — expect PASS. Run `AI_SERVER_RUN_DB_TESTS=1 pytest tests/test_migrations.py::test_migrations_apply_cleanly -q` with a DSN whose database name is a throwaway (see Task 4 Step 1 for the DSN recipe) — expect PASS or a documented skip.
- [ ] **Step 6: Commit** `feat(desk): migration 009 and ledger models (Project Desk phase 1)`.

### Task 2: Desk config and settings

**Files:**
- Create: `desk.yml`, `src/desk/__init__.py`, `src/desk/config.py`, `tests/test_desk_config.py`
- Modify: `src/config.py`

**Interfaces — Produces:**

```python
# src/config.py (new fields on Settings)
desk_enabled: bool = True
desk_weekly_budget_usd: float = 40.0
desk_system_wakes_per_day: int = 6

# src/desk/config.py
@dataclass(frozen=True)
class RepoSpec:   name: str; paths: tuple[str, ...]; fetch: bool
@dataclass(frozen=True)
class Persona:    name: str; voice: str
@dataclass(frozen=True)
class SeedCard:   kind: str; title: str; why: str; unblocks: str; steps: tuple[str, ...]; effort: str; severity: str; source_ref: str
@dataclass(frozen=True)
class DeskSpec:
    id: str; label: str; projects: tuple[str, ...]; primary: str | None
    repos: tuple[RepoSpec, ...]; skill_prefixes: tuple[str, ...]; sources: tuple[str, ...]
    pm: Persona; bench: tuple[Persona, ...]; seed: tuple[SeedCard, ...]; active: bool
class DeskConfigError(ValueError): ...
def load_desks(path: Path | None = None) -> dict[str, DeskSpec]   # ordered as in the file; cached per (path, mtime)
def get_desk(desk_id: str) -> DeskSpec                             # KeyError → DeskConfigError
def desk_for_job(kind: str | None, project_slug: str | None, desks: Mapping[str, DeskSpec]) -> str | None
```

`desk.yml` holds the eight desks of §5.2 exactly (ids `atlas`, `sportsbetting`, `moneymachine`, `pickem`, `baseball-bingo`, `content-forge`, `knowledge`, `platform`; PM names Ledger, Vig, Penny, Gus, Dottie, Quill, Sage, Alfred with the voices of §5.2; two bench personas each). `platform` has `primary: null`, `projects: []`, repo `ai-server` with `paths: ["{server_root}"]`. Each project repo lists `paths: ["{projects_dir}/<slug>", "~/Documents/repos/<slug>"]` (runtime clone first, because the launchd runner can always read it) and `fetch: true`. `{server_root}` and `{projects_dir}` are expanded from `settings`; `~` with `Path.expanduser`. `active: true` for atlas, sportsbetting, moneymachine, platform. `platform.seed` holds the three launch cards: "Put Cloudflare Access in front of the dashboard hostname" (severity high, `source_ref: spec-2026-12-02-project-desk#S4`), "Commit the prepared two-line ORG.md change" (`…#S3`, steps include the exact diff from Task 12) and "Narrow the public `/api` proxy on the apex hostname to `/api/projects/public`" (`…#5.11`; steps: the Caddyfile edit and `caddy reload`, to be done on the server because a deploy does not reload Caddy). `platform.sources` includes the spec so the platform PM seeds §12's findings as cards at intake.

Validation rules (each raises `DeskConfigError` naming the desk and field): id matches `^[a-z][a-z0-9-]{1,31}$`; ids unique; `primary` is in `projects` or null; a project slug belongs to at most one desk; PM and bench names unique across the file; seed `kind` is `owner_action`; `severity` in `SEVERITIES`.

`desk_for_job`: the desk whose `projects` contains `project_slug`; else the desk with the longest `skill_prefixes` entry that `kind` starts with; else `None`.

- [ ] **Step 1: Tests** (`tests/test_desk_config.py`): `test_repo_file_loads_eight_desks` (ids and PM names exactly as above, in order); `test_duplicate_project_rejected`; `test_primary_must_be_listed`; `test_bad_id_rejected`; `test_placeholders_expand` (`{projects_dir}/atlas` → `settings.projects_dir / "atlas"`); `test_desk_for_job` (`("atlas-build", None)` → `atlas`; `("task", "pickem")` → `pickem`; `("server-upkeep", None)` → `platform`; `("chat", None)` → `None`); `test_seed_cards_present_on_platform`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement** config loader, `desk.yml`, settings fields. **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(desk): desk.yml roster and config loader`.

### Task 3: Pure rules

**Files:** Create `src/desk/rules.py`, `tests/test_desk_rules.py`.

**Interfaces — Produces** (all pure; no imports from `src.db`):

```python
# the vocabularies listed under "Shared names" live here
MAX_TITLE = 200; MAX_BODY = 8000; MAX_LIST = 20; MAX_LIST_ITEM = 500
def clip(text: str | None, limit: int) -> str | None            # strips, cuts with a trailing "…"
def validate_item(kind: str, fields: dict) -> list[str]         # sentences; [] = valid
def validate_status(kind: str, status: str) -> str | None       # sentence or None
def is_open(status: str) -> bool                                # not in TERMINAL_STATUSES
def validate_delivery(fields: dict) -> list[str]
def needs_you_key(item) -> tuple                                # sort: severity high first, then oldest created_at
def is_snoozed(item, now: datetime) -> bool
def board_column(item) -> str | None                            # "working" | "blocked" | None for a card on the board
def check_note(item, *, now: datetime, orders_enabled: bool, pm_active: bool) -> str
def parse_trailers(body: str | None) -> dict[str, str]          # {"job": uuid-str, "desk-order": uuid-str}, lower-cased keys, invalid UUIDs dropped
def humanize_age(then: datetime, now: datetime) -> str          # "40 s", "12 min", "3 h", "2 d", "8 wk"
def week_overhead_ok(spent_usd: float, budget_usd: float) -> bool
def is_desk_job(payload: dict | None) -> bool                  # payload has a dict under "desk"
def may_system_wake(*, wakes_today: int, cap: int, paused: bool, queue_depth: int, overhead_ok: bool) -> tuple[bool, str]
```

Rules the tests pin:
- `validate_item`: `title` required, non-blank; `kind` in `ITEM_KINDS`; `status`, when given, allowed for the kind; `severity` in `SEVERITIES`; `blocked_on` in `BLOCKED_ON` and required when status is `blocked`; an `owner_action` requires `why`, and either non-empty `steps` or a `question`, and `source_ref` (§5.9: "It must carry…"); `acceptance`, `plan`, `steps` are lists of at most `MAX_LIST` strings.
- `validate_delivery`: `what` and `why` required; `why_source` required — the literal `"not recorded"` is accepted (§5.5); `source` in `("request","loop","session")`.
- `board_column`: request or workstream with status `blocked` or `needs_owner` → `"blocked"`; status in `("planned","working","verifying")` or an `open` request → `"working"`; everything else → `None`.
- `check_note` wording (exact prefixes): delivered/closed → `"Delivered"`; cancelled → `"Cancelled"`; `needs_owner` → `"Not delivered: waiting on you — "` + `blocked_reason or "see Needs you"`; `blocked` → `"Not delivered: blocked on {blocked_on} — {blocked_reason}"`; `open` with `pm_active` false → `"Not delivered: no manager is active on this desk"`; `open` → `"Not delivered: recorded {age} ago, not planned yet"`; `planned` with `orders_enabled` false → `"Not delivered: planned {age} ago; building from the Desk is not switched on yet"`; `planned`/`working`/`verifying` otherwise → `"Not delivered: {status} for {age}"`.
- `may_system_wake` returns `(False, reason)` with reason one of `"claude window paused"`, `"queue is busy"` (depth ≥ 8), `"daily wake cap reached"`, `"weekly desk budget used"`, checked in that order; else `(True, "")`.

- [ ] **Step 1: Tests** — one test per bullet above with the exact strings, plus `test_parse_trailers_ignores_garbage` and `test_clip`. **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(desk): pure ledger rules`.

### Task 4: Store

**Files:** Create `src/desk/store.py`, `tests/desk_pg.py` (fixture module), `tests/test_desk_store_pg.py`.

**Interfaces — Consumes:** Task 1 models, Task 3 vocabularies. **Produces** (all `async`, each opens its own `async_session()`; rows are returned as detached ORM objects):

```python
class LedgerUnavailable(RuntimeError): ...        # raised by every function when a desk_* table is missing
async def log_event(desk_id: str | None, actor: str, event: str, *, item_id=None, order_id=None, job_id=None, data: dict | None = None) -> None
# managers
async def current_manager(desk_id: str) -> DeskManager | None            # status active or paused
async def list_managers(include_fired: bool = False) -> list[DeskManager]
async def hire_manager(desk_id: str, name: str, persona: str, *, generation: int = 1, model: str | None = None) -> DeskManager
async def update_manager(manager_id, **fields) -> None
# items
async def create_item(desk_id: str, kind: str, fields: dict, *, created_by: str) -> DeskItem
async def upsert_item_by_source(desk_id: str, kind: str, fields: dict, *, created_by: str) -> tuple[DeskItem, bool]   # (row, created); matches an OPEN row on (desk_id, source_ref)
async def update_item(item_id, fields: dict, *, touch_as_of: bool = False) -> DeskItem | None
async def get_item(item_id) -> DeskItem | None
async def list_items(*, desk_id: str | None = None, kinds: Sequence[str] | None = None, open_only: bool = True, limit: int = 200) -> list[DeskItem]
async def set_check_notes(notes: Sequence[tuple[Any, str]], now: datetime) -> None
# messages
async def add_message(desk_id: str, author: str, body: str, *, manager_id=None, item_id=None, job_id=None) -> DeskMessage
async def list_messages(desk_id: str, *, limit: int = 100, before: datetime | None = None) -> list[DeskMessage]     # oldest first
async def unanswered_owner_messages(desk_id: str | None = None) -> list[DeskMessage]
async def mark_answered(message_ids: Sequence[Any], now: datetime) -> int
async def bump_wake_attempts(message_ids: Sequence[Any]) -> None
# deliveries
async def add_delivery(desk_id: str, fields: dict) -> tuple[DeskDelivery, bool]      # (row, created); dedupes on (desk_id, dedupe_key)
async def list_deliveries(*, desk_id: str | None = None, since: datetime | None = None, limit: int = 50) -> list[DeskDelivery]
# commits
async def add_commits(rows: Sequence[dict]) -> int                                    # INSERT … ON CONFLICT (repo, sha) DO NOTHING; returns inserted count
async def list_commits(desk_id: str, *, since: datetime | None = None, limit: int = 50) -> list[DeskCommit]
async def last_commit_at(desk_id: str) -> datetime | None
# jobs (read-only)
async def desk_jobs(desk: DeskSpec, *, since: datetime, limit: int = 50) -> list[Job]   # payload.project_slug in desk.projects OR kind starts with a skill prefix OR payload.desk.desk_id == desk.id
async def pm_jobs_in_flight(desk_id: str) -> list[Job]                                   # kind 'pm', status queued|running, payload.desk.desk_id == desk_id
async def desk_overhead_usd(since: datetime) -> float                                    # sum(cost_usd_list) over jobs with kind in DESK_KINDS
async def system_wakes_today(desk_id: str, day_start: datetime) -> int                   # count desk_events event='pm_wake' data.source='system'
async def counts_by_desk(since: datetime) -> dict[str, dict[str, int]]                   # {"atlas": {"working": 3, "blocked": 0, "shipped": 5}}
```

`LedgerUnavailable` is raised by wrapping each function body: an `asyncpg.UndefinedTableError` (reached through `sqlalchemy.exc.ProgrammingError.orig`) becomes `LedgerUnavailable("desk ledger tables are missing — migration 009 has not run")`. Other database errors propagate unchanged.

JSON-path filters on `jobs.payload` use `Job.payload["desk"]["desk_id"].as_string()` and are always combined with an indexed predicate (`created_at >=` or `status IN`) so no query scans the table.

- [ ] **Step 1: Fixture.** `tests/desk_pg.py` exposes `pg_ledger` (async fixture, skipped unless `AI_SERVER_RUN_DB_TESTS=1`): derive a throwaway DSN by replacing the database name of `os.environ["POSTGRES_DSN"]` with `aiserver_desk_test_<8 hex>`, `createdb` it (skip on failure, as `test_migrations.py` does), create only `jobs`, `projects`, `schedules`, `tasks` and the `desk_*` tables with `Base.metadata.create_all`, monkeypatch `src.desk.store.async_session` to a sessionmaker on that engine, `dropdb` in teardown. Refuse to run (raise) if the derived database name does not start with `aiserver_desk_test_`.
- [ ] **Step 2: Tests** (`tests/test_desk_store_pg.py`, all using `pg_ledger`): `test_one_current_manager_per_desk` (second `hire_manager` while one is active raises `IntegrityError`; after `update_manager(status="fired")` it succeeds); `test_upsert_by_source_updates_open_row_and_creates_after_close`; `test_unanswered_then_answered`; `test_add_commits_is_idempotent` (same `(repo, sha)` twice → 1 row, second call returns 0); `test_delivery_dedupe`; `test_counts_by_desk`; `test_pm_jobs_in_flight_filters_by_desk`; `test_desk_overhead_sums_only_desk_kinds`. Always-on (no database) test in the same file: `test_missing_table_becomes_ledger_unavailable` — monkeypatch `store.async_session` with a fake whose `execute` raises `ProgrammingError(orig=UndefinedTableError())` and assert `LedgerUnavailable`.
- [ ] **Step 3: Run** `pytest tests/test_desk_store_pg.py -q` — the always-on test FAILS, the rest skip. **Step 4: Implement.** **Step 5: Run** both ways: default (1 passed, rest skipped) and `AI_SERVER_RUN_DB_TESTS=1` with the local Postgres DSN — all PASS.
- [ ] **Step 6: Commit** `feat(desk): ledger store`.

### Task 5: Commit collector

**Files:** Create `src/desk/collector.py`, `tests/test_desk_collector.py`.

**Interfaces — Consumes:** `DeskSpec`/`RepoSpec`, `rules.parse_trailers`, `store.add_commits`, `store.log_event`. **Produces:**

```python
GIT_TIMEOUT_S = 20; MAX_COMMITS_PER_REPO = 200; LOOKBACK_DAYS = 45
LOG_FORMAT = "%H%x1f%an%x1f%cI%x1f%s%x1f%b%x1e"
def parse_git_log(raw: bytes) -> list[dict]          # keys sha, author, committed_at (aware datetime), subject, body
def pick_repo_path(repo: RepoSpec, exists=Path.exists) -> Path | None    # first path that is a directory containing .git
def log_ref(repo_path: Path, run=subprocess.run) -> str                  # "origin/HEAD" target if it resolves, else "origin/main", "origin/master", else "HEAD"
def read_repo(repo: RepoSpec, *, run=subprocess.run) -> tuple[list[dict], str | None]   # (commits, problem); never raises
async def collect_once(desks: Mapping[str, DeskSpec]) -> dict[str, int]    # desk_id → inserted; git runs in asyncio.to_thread
```

`read_repo` runs, with `timeout=GIT_TIMEOUT_S` and `GIT_TERMINAL_PROMPT=0`: an optional `git fetch --quiet --no-tags origin` (only when `repo.fetch`; a fetch failure is recorded as the problem string but the log still runs), then `git log -n 200 --since=45.days --format=<LOG_FORMAT> <ref>`. Output is decoded with `errors="replace"`. Each commit dict gets `job_id` / `order_id` from `parse_trailers(body)` and `body` clipped to 4,000 characters. A missing path, a non-git directory, a timeout or a non-zero exit returns `([], "<one sentence>")`. `collect_once` writes one `collector_problem` event per repo per problem per day (dedupe by reading today's events in memory for the process: a module-level `dict[(repo, problem), date]`).

- [ ] **Step 1: Tests:** `test_parse_git_log_basic` (two records, trailers in body); `test_parse_git_log_tolerates_bad_bytes` (`b"\xff\xfe"` in a subject); `test_pick_repo_path_prefers_first_existing`; `test_read_repo_real_git` (build a temp repo with `git init`, two commits, one with a `Job: <uuid>` trailer; assert 2 commits and the `job_id`); `test_collect_skips_unreadable_repo` (one desk with a missing path and one with the temp repo; fake `store.add_commits` records rows; the missing one yields 0 and a `collector_problem` event, the other inserts 2); `test_read_repo_timeout_is_a_problem_not_an_exception` (`run` raising `subprocess.TimeoutExpired`).
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS. **Step 5: Commit** `feat(desk): commit collector`.

### Task 6: Actions

**Files:** Create `src/desk/actions.py`, `tests/test_desk_actions.py`. Modify `src/db.py` (comment on `QUEUE_JOBS`: the Desk's owner-message wake is a third front-of-queue producer).

**Interfaces — Consumes:** store, rules, config, `src.models.Job`, `src.db.redis`/`QUEUE_JOBS`. **Produces:**

```python
ITEM_ACTIONS = ("answer", "done", "snooze", "dismiss", "nudge", "cancel", "reopen")
class ActionRefused(ValueError): ...                 # message is shown to the owner verbatim
def pm_job_description(desk: DeskSpec, mode: str, note: str = "") -> str     # "desk=<id> mode=<mode>" + (" — " + note[:300] if note)
def pm_job_payload(desk: DeskSpec, mode: str, *, model: str | None = None) -> dict
async def enqueue_pm(desk_id: str, mode: str, *, source: str, note: str = "", front: bool = False) -> Job | None
async def ensure_managers(desks: Mapping[str, DeskSpec]) -> list[str]        # hires generation 1 where a desk has no current PM; returns desk ids hired
async def ensure_seed_cards(desks: Mapping[str, DeskSpec]) -> int            # upsert_item_by_source for every SeedCard; returns created count
async def post_owner_message(desk_id: str, body: str) -> DeskMessage
async def item_action(item_id: str, action: str, *, answer: str | None = None, days: int | None = None) -> DeskItem
async def request_intake(desk_id: str) -> Job | None
```

Rules:
- `enqueue_pm` returns `None` without enqueuing when the desk's manager is missing or `paused`/`fired`, when `settings.desk_enabled` is false, or when a `pm` job for the desk is already **queued** (`pm_jobs_in_flight`); a **running** one does not block (the new message arrived after it read the ledger). `source` is `"owner"` or `"system"`; a `pm_wake` event is logged with `{"mode", "source"}`. `front=True` inserts the row then `LPUSH`es; otherwise `RPUSH`. The job has `created_by="desk"` and `payload.model="claude-sonnet-4-6"` when `mode == "standup"` (§5.5).
- `post_owner_message`: body stripped, 1–`MAX_BODY` characters or `ActionRefused`; unknown desk → `ActionRefused`; writes the message, then `enqueue_pm(desk_id, "respond", source="owner", note=body, front=True)`. With `desk_enabled` false it refuses: "The Desk is switched off (DESK_ENABLED=0)".
- `item_action`: `answer` — owner_action only, needs non-blank `answer`, stores it, sets status `done`, wakes the PM (`respond`, front); `done` — owner_action only, status `done`, wakes the PM; `snooze` — sets `snoozed_until = now + days` (default 3, 1–30); `dismiss` — owner_action or proposal, status `dismissed`; `nudge` — request or workstream, wakes the PM with note `"nudge: <title>"`; `cancel` — request, status `cancelled`; `reopen` — a terminal request or owner_action goes back to `open`. Any other pairing → `ActionRefused("<action> is not available for a <kind>")`. Every action sets `updated_at`, `closed_at` when it lands in a terminal status, and logs an `owner_<action>` event.
- `request_intake`: `enqueue_pm(desk_id, "intake", source="owner")`; refuses with `ActionRefused` when a `pm` job for the desk is already in flight.

- [ ] **Step 1: Tests** (store and redis faked with small in-memory stand-ins defined in the test file; `fake_redis` fixture for the queue): `test_owner_message_enqueues_once` (two messages while a job is queued → one job, two messages, queue length 1, job at the FRONT of a queue that already held another id); `test_running_pm_does_not_block_a_new_wake`; `test_paused_manager_is_not_woken`; `test_standup_runs_on_sonnet`; `test_payload_omits_project_slug_for_platform`; `test_answer_requires_text`; `test_snooze_bounds`; `test_action_kind_matrix` (parametrized over the table above); `test_ensure_managers_hires_missing_only`; `test_ensure_seed_cards_idempotent`; `test_post_refused_when_disabled`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS. **Step 5: Commit** `feat(desk): owner and system actions`.

### Task 7: PM tools and the `desk` MCP server

**Files:** Create `src/desk/tools.py`, `src/runner/mcp_desk.py`, `tests/test_desk_tools.py`. Modify `src/runner/session.py` (MCP injection block only).

**Interfaces — Consumes:** store, rules, config. **Produces:**

```python
# src/desk/tools.py
@dataclass(frozen=True)
class ToolContext:  desk_id: str; role: str; mode: str; job_id: str; manager_id: str | None; manager_name: str
class ToolRefused(ValueError): ...
def context_from_job(job) -> ToolContext | None                 # None when payload.desk is absent or malformed
TOOL_SPECS: tuple[ToolSpec, ...]                                # name, description, schema (dict[str, type]), handler
async def desk_brief(ctx, args) -> dict
async def desk_item(ctx, args) -> dict            # {"id"}
async def desk_commits(ctx, args) -> dict         # {"since_days"?: int ≤ 45, "limit"?: int ≤ 100}
async def desk_jobs(ctx, args) -> dict            # {"since_days"?: int ≤ 30, "limit"?: int ≤ 50}
async def post_message(ctx, args) -> dict         # {"body", "reply_to"?: [message ids], "item_id"?}
async def upsert_item(ctx, args) -> dict          # {"kind","title", …item fields…}; source_ref given → upsert_item_by_source
async def update_item(ctx, args) -> dict          # {"id", …fields…, "verified"?: bool}
async def record_delivery(ctx, args) -> dict      # {"what","why","why_source","source", "evidence"?, "item_id"?, "delivered_at"?, "dedupe_key"?}
async def set_brief(ctx, args) -> dict            # {"brief"} ≤ 4000 chars
def render(result: dict) -> str                    # compact JSON, ≤ 24,000 characters, lists truncated with a "…N more" marker

# src/runner/mcp_desk.py
TOOL_NAMES: tuple[str, ...]            # "mcp__desk__<name>" for every TOOL_SPECS entry, same order
def create_server(job)                 # McpSdkServerConfig; every tool returns {"content":[{"type":"text","text":…}]} and "is_error": True on ToolRefused/LedgerUnavailable
```

Behaviour:
- Every handler refuses when `ctx.role != "pm"`. Every item, message or delivery id must belong to `ctx.desk_id`, else `ToolRefused("that item belongs to another desk")`. Malformed UUID → `ToolRefused("not a valid id: …")`.
- `desk_brief` returns: `you` (name, voice, generation, desk label, mode), `today` (ISO date), `desk` (projects, primary, sources, repos by name), `brief`, `unanswered` (owner messages: id, body, age), `needs_you`, `working`, `blocked` (cards: id, kind, title, status, as_of age, check_note), `recent_deliveries` (10), `lessons` (empty list in Phase 1), `orders_enabled: false`, `budget` (`{"week_overhead_usd", "limit_usd"}`).
- `upsert_item` / `update_item` run `rules.validate_item` / `validate_status` and return the sentences as `ToolRefused`. A PM may not create a `request` with `source="owner"` (requests from the owner are created only by turning an owner message into one: `upsert_item(kind="request", from_message=<id>)` copies the message body into `body` and sets `source="owner"`). `update_item(verified=true)` sets `as_of = now`. Text fields are clipped with `rules.clip`. A PM cannot set `answer`, `snoozed_until`, `check_note`.
- `post_message` writes an author `pm` message and marks every `reply_to` id (owner messages of this desk only) answered.
- `record_delivery` runs `rules.validate_delivery`; when `item_id` names a request of this desk it sets that request to `delivered`.
- Every write logs a `desk_events` row (`actor="pm:<name>"`, event = tool name, `job_id`) and an `audit_log.append(job_id, "desk_tool", tool=…, ok=…)` line.
- `session.py`: after the `needs-dispatch-mcp` block add `if "needs-desk-mcp" in skill_tags:` → `mcp_servers["desk"] = create_desk_mcp(job)`; in the tool-name block, `if "desk" in mcp_servers: mcp_tool_names += list(mcp_desk.TOOL_NAMES)`.

- [ ] **Step 1: Tests** (store faked in memory): `test_context_from_job`; `test_brief_shape_and_size` (keys above; 300 cards → rendered text ≤ 24,000 chars and says how many were left out); `test_tools_refuse_cross_desk_item`; `test_tools_clip_and_validate` (201-char title → clipped to 200; owner_action without `why` → refused with the rule's sentence; unknown status refused); `test_request_from_message_copies_owner_words`; `test_pm_cannot_claim_owner_source`; `test_post_message_marks_only_own_desk_answered`; `test_record_delivery_requires_why_source` and `test_record_delivery_marks_request_delivered`; `test_ledger_unavailable_is_an_error_result`; `test_tool_names_match_specs`; `test_session_wires_desk_tools` (call `session._build_options` the way `tests/test_mcp_tools.py` does for dispatch, with a skill config tagged `needs-desk-mcp`; assert `"desk"` in `mcp_servers` and every `TOOL_NAMES` entry in `allowed_tools`).
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** `pytest tests/test_desk_tools.py tests/test_mcp_tools.py -q` — PASS. **Step 5: Commit** `feat(desk): PM tools and the desk MCP server`.

### Task 8: The `pm` skill and its charter

**Files:** Create `skills/pm/SKILL.md`, `.context/org/divisions/project-office/CHARTER.md`, `tests/test_desk_skill.py`. Modify `.context/SKILLS_REGISTRY.md` (row for `pm`), and any test that pins the skill count (`grep -rn "len(skills)\|== 8[0-9]" tests/` and update what it finds).

Frontmatter (exact):

```yaml
name: pm
description: "Project manager for one desk (description: desk=<id> mode=<intake|respond|standup>). Read-only. Keeps that desk's board true from primary sources, answers the owner in the Desk chat, and records requests with acceptance criteria."
model: claude-opus-5
effort: high
permission_mode: acceptEdits
required_tools: [Read, Glob, Grep, Bash]
max_turns: 60
isolation: workspace
role: manager
division: project-office
privilege_class: read-only
tags: [project-office, management, read-only, needs-desk-mcp]
context_files: [".context/org/divisions/project-office/CHARTER.md"]
```

Body sections, in this order, written as instructions to the PM: **Who you are** (call `desk_brief` first, every time; your name, voice and desk come from it; speak in that voice in messages only, never in cards). **What you may and may not do** (read-only: no edits, commits, pushes, restarts, deploys; INV-22: never anything that places or prepares an order; you change the world only through the `desk` tools). **The board's rules** (a card is true or it is not on the board; every card cites a primary source in `source_ref`; never invent a "why" — quote the CHANGELOG, commit body or the owner's words, else write `not recorded`; an owner action exists only if the owner alone can do it and must carry why, what it unblocks, exact steps or the exact question, effort and source; re-verify before you keep a card, and mark what you verified with `verified: true`). **Mode: intake** (read the desk's `sources`, the last 45 days from `desk_commits`, `desk_jobs`; write workstreams for work in flight, owner actions verified against their source, one delivery per shipped thing in the last 30 days with `dedupe_key` = its head commit sha, then `set_brief` in ≤ 10 lines; finish with one message to the owner saying what you found and what you could not verify). **Mode: respond** (for each unanswered owner message: a question → answer it from primary sources and `post_message(reply_to=[id])`; a request → `upsert_item(kind="request", from_message=id)` with acceptance criteria and a short plan, status `planned`, then reply with the plan and say plainly that building from the Desk arrives in the next phase; if only the owner can unblock it, raise the owner action). **Mode: standup** (re-verify every open card against its source; close what the world resolved, with evidence; record deliveries since `last_standup`; refresh the brief; post a message only if something changed that the owner would want to know, in three lines or fewer). **Final message** (one paragraph: what changed on the board, what is unverified). **Gotchas** (the clone is a snapshot — use `desk_commits` for what is newest; the `platform` desk's clone is the server repo; the tools refuse ids from other desks; `git log`, `cat`, `ls`, `grep` are allowed, anything that writes is denied by the hook; do not use `psql`).

Charter: front-matter like the moneymachine charter (`id: charter-project-office`, `type: charter`, `status: living`, `date: 2026-12-02`); Manager: none — "answers to the owner directly"; Roster table with the one row `| pm | manager | read-only | … |`; Standards: read-only, primary sources, no invented why, bounded overhead ($40 a week list-equivalent), firing is the owner's.

- [ ] **Step 1: Test** (`tests/test_desk_skill.py`): `load_skill("pm")` has `privilege_class == "read-only"`, `isolation == "workspace"`, `role == "manager"`, `"needs-desk-mcp" in tags`, `"needs-dispatch-mcp" not in tags`, `model == "claude-opus-5"`; the body contains the three `Mode:` headings and a `## Gotchas` heading; `scripts/lint_docs.run_all()` returns no warnings.
- [ ] **Step 2: Run** — FAIL. **Step 3: Write the skill, the charter, the registry row.** **Step 4: Run** `pytest tests/test_desk_skill.py tests/test_doc_lint.py tests/test_skill_contracts.py -q` — PASS. **Step 5: Commit** `feat(desk): pm skill and project-office charter`.

### Task 9: The tick and runner wiring

**Files:** Create `src/desk/tick.py`, `tests/test_desk_tick.py`. Modify `src/runner/main.py` (three places), `.context/modules/runner/CHANGELOG.md`.

**Interfaces — Consumes:** config, store, rules, collector, actions, `src.runner.quota`, `src.db.redis`. **Produces:**

```python
TICK_SECONDS = 60; COLLECT_EVERY_S = 600; REWAKE_AFTER_S = 180; MAX_REWAKES = 3; STANDUP_EVERY_H = 20
@dataclass
class TickState:  last_collect: datetime | None = None; started: bool = False; ledger_down_logged: bool = False
async def tick_once(now: datetime, state: TickState) -> dict[str, Any]      # summary counts; raises nothing but LedgerUnavailable
async def desk_loop(shutdown: asyncio.Event) -> None
def standup_due(manager, *, last_activity_at: datetime | None, now: datetime) -> bool
```

`tick_once`, in order, returning immediately with `{"disabled": True}` when `settings.desk_enabled` is false:
1. First call only (`state.started` false): `ensure_managers`, `ensure_seed_cards`.
2. Collector when `last_collect` is None or older than `COLLECT_EVERY_S`.
3. Check notes: for every open `request`, `rules.check_note(...)`; `store.set_check_notes` writes only rows whose note text changed or whose `checked_at` is older than 10 minutes.
4. Unanswered owner messages older than `REWAKE_AFTER_S` with no `pm` job in flight for that desk: when `wake_attempts < MAX_REWAKES`, `bump_wake_attempts` and `enqueue_pm(..., "respond", source="owner", front=True)`; when it reaches `MAX_REWAKES`, post one system message — "`<PM name>` did not answer after 3 tries. The last job is linked in the activity feed." — and mark the messages answered so the loop stops.
5. Standup: for each desk with an active manager whose `last_intake_at` is set, when `standup_due(...)` and `rules.may_system_wake(...)` allows, `enqueue_pm(desk, "standup", source="system")`. `standup_due` is true when `last_activity_at` (latest of the desk's newest commit and newest non-desk job) is later than `last_standup_at or last_intake_at` and at least `STANDUP_EVERY_H` hours have passed since that same time. The paused flag comes from `quota.is_paused()` (use the function the job loop uses; read `src/runner/quota.py` for its exact name), queue depth from `LLEN jobs:queue`.

`desk_loop`: stdlib logger; `while not shutdown.is_set()`: `try: await tick_once(now, state)`; `except LedgerUnavailable` → log once per process at WARNING ("desk ledger missing; the tick is idle until migration 009 runs"); `except Exception` → `logger.exception("desk tick failed (non-fatal)")`; then wait `TICK_SECONDS` on `shutdown` exactly as `events.event_loop` does. The function returns only when `shutdown` is set.

`main.py` changes: (a) add `asyncio.create_task(desk_loop(_shutdown), name="desk_loop")` to the `tasks` list in `main()`; (b) at the top of `_maybe_escalate`: a job whose payload has a `desk` key is not escalated — `audit_log.append(str(job.id), "escalation_skipped", reason="desk job")` and return; (c) at the top of `_enqueue_job_notice` after the row is loaded: a job whose payload has a `desk` key gets no Telegram card (§5.9, §10.20). Both checks go through one pure helper `is_desk_job(payload: dict | None) -> bool` defined in `src/desk/rules.py`.

Manager timestamps: the PM job's end is observed by the tick, not by `main.py` — step 6 of `tick_once`: for each manager, look at its desk's newest **completed** `pm` job since the stored timestamp and set `last_intake_at` / `last_standup_at` from `completed_at` by mode; a newest job that **failed** increments `failed_streak` once per job (remember the job id in `desk_events` as `pm_job_failed`), a completed one resets it to 0. (Pausing a PM at streak 3 is Phase 2.)

- [ ] **Step 1: Tests** (store/actions/collector faked): `test_disabled_tick_does_nothing`; `test_first_tick_hires_and_seeds_once`; `test_collect_interval`; `test_check_notes_written_only_on_change`; `test_unanswered_message_rewake_caps_at_three` (three ticks re-wake, the fourth posts the system message and marks answered, a fifth does nothing); `test_no_rewake_while_pm_in_flight`; `test_standup_due_rules` (no intake yet → false; activity after last standup but 5 h ago → false; 21 h → true; no new activity → false); `test_standup_respects_budget_and_pause`; `test_manager_timestamps_follow_completed_jobs`; `test_loop_survives_a_failing_tick` (`tick_once` patched to raise `RuntimeError` then `LedgerUnavailable`; `TICK_SECONDS` patched to 0.01; the loop keeps iterating until `shutdown` is set and then returns); `test_is_desk_job`; in `tests/test_notify_runner_hooks.py` style, `test_desk_job_gets_no_card_and_no_escalation` (call `_maybe_escalate` and `_enqueue_job_notice` with a job whose payload has `desk`; assert no enqueue and no notice).
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** `pytest tests/test_desk_tick.py tests/test_notify_runner_hooks.py tests/test_events.py -q` — PASS. **Step 5: Commit** `feat(desk): the tick, and desk jobs skip escalation and failure cards`.

### Task 10: Views and the API

**Files:** Create `src/desk/views.py`, `src/gateway/desk_api.py`, `tests/test_desk_views.py`, `tests/test_desk_api.py`. Modify `src/gateway/web.py` (two hunks: include the router at the end of the file; `index()` returns a redirect to `/desk`), `.context/modules/gateway/CHANGELOG.md`.

**Interfaces — Produces:**

```python
# src/desk/views.py (pure; `now` passed in)
def card(item, now) -> dict            # id, desk_id, kind, title, status, blocked_on, blocked_reason, severity, effort, why, unblocks, steps, question, answer, acceptance, plan, source, source_ref, check_note, as_of, as_of_age, created_at, snoozed
def delivery_card(d, now) -> dict      # id, desk_id, what, why, why_source, evidence, lanes, source, live, cost_usd_list, feedback, delivered_at, age
def message_out(m) -> dict             # id, author, body, item_id, job_id, created_at, answered
def manager_out(m, desk) -> dict       # desk_id, name, voice, generation, status, briefed (bool), last_standup_at, last_intake_at
def commit_out(c) -> dict; def job_out(j) -> dict     # job_out: id, kind, status, created_at, completed_at, cost_usd_list, lane (provider/model), summary (≤ 200 chars)
def build_home(*, desks, managers, needs_you, counts, fleet, now) -> dict
def build_project(*, desk, manager, items, deliveries, messages, commits, jobs, now) -> dict
def build_fleet(*, paused_until, queue_depth, providers_enabled, lane_paused, overhead_usd, budget_usd, desk_enabled) -> dict

# src/gateway/desk_api.py
router = APIRouter()                    # every route depends on require_owner
def require_owner(request, creds) -> None      # delegates to web._check_auth (imported inside the function)
APP_DIR: Path                           # settings.server_root / "desk_app"
def safe_app_path(rel: str) -> Path | None     # resolved path inside APP_DIR with an allowed suffix, else None
```

Routes: `GET /api/desk/home`; `GET /api/desk/fleet`; `GET /api/desk/projects/{desk_id}`; `GET /api/desk/projects/{desk_id}/messages?before=`; `POST /api/desk/projects/{desk_id}/messages` `{body}`; `POST /api/desk/projects/{desk_id}/manager/intake`; `GET /api/desk/items/{item_id}`; `POST /api/desk/items/{item_id}/actions` `{action, answer?, days?}`; `GET /api/desk/deliveries?desk=&days=`; `GET /desk` and `GET /desk/{path:path}` (static; `GET /desk` serves `index.html`); `GET /classic` (returns `web._INDEX_HTML`).

Shapes the app relies on:
- `home`: `{"fleet": …, "needs_you": [card + "desk_label"], "desks": [{"id","label","pm": manager_out, "working": n, "blocked": n, "shipped_7d": n, "last_shipped_at", "checked_age", "briefed": bool, "active": bool}], "generated_at"}`. `needs_you` = open `owner_action` items not snoozed, sorted by `rules.needs_you_key`.
- `project`: `{"desk": {id,label,projects}, "pm": manager_out, "working": [card], "blocked": [card], "delivered": [delivery_card] (30 days), "suggests": [] , "needs_you": [card], "messages": [message_out] (last 100), "activity": {"commits": [commit_out] (30), "jobs": [job_out] (30)}, "pm_busy": bool}`.
- Errors: `ActionRefused` → 400 `{"detail": "<sentence>"}`; unknown desk or item → 404; `LedgerUnavailable` → 503 `{"detail": "The Desk's tables are not there yet — the database migration has not run."}`; `DESK_ENABLED=0` → every POST answers 409 `{"detail": "The Desk is switched off (DESK_ENABLED=0)."}` while GETs still work.
- Static: allowed suffixes `.html .js .css .svg .png .ico .woff2`; `Cache-Control: no-cache`; anything else, a missing file, or a path resolving outside `APP_DIR` → 404.

- [ ] **Step 1: Tests.** `tests/test_desk_views.py`: `test_home_orders_needs_you_and_hides_snoozed`; `test_project_columns` (uses `rules.board_column`); `test_job_out_never_says_spent` (keys are `cost_usd_list`, no key containing `spent` or `billed`). `tests/test_desk_api.py` (TestClient, `web.app.dependency_overrides[web._check_auth] = lambda: None`, store and actions monkeypatched): `test_home_ok`; `test_home_requires_auth` (no override, `settings.web_auth_token` monkeypatched to `"t"` → 401; with `Authorization: Bearer t` → 200); `test_home_503_when_ledger_missing`; `test_post_message_400_on_refusal`; `test_post_409_when_disabled`; `test_unknown_desk_404`; `test_action_roundtrip`; `test_static_route_refuses_traversal` (`/desk/../.env`, `/desk/%2e%2e/%2e%2e/.env`, `/desk/app.py` → 404; `/desk/app.js` → 200 with a JavaScript content type); `test_root_redirects_to_desk` (`GET /` → 307 to `/desk`); `test_classic_serves_old_dashboard` (body contains `<th>Provider</th>`).
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** In `web.py`, `index()`'s body becomes `return RedirectResponse("/desk", status_code=307)`, and the last lines of the file are `from src.gateway import desk_api  # noqa: E402` and `app.include_router(desk_api.router)`. Verify with `git diff -U0 src/gateway/web.py | grep -E '^[-+].*(_check_auth|HTTPBasic|web_auth_token|WEB_AUTH_TOKEN)'` — expect no output. **Step 4: Run** `pytest tests/test_desk_views.py tests/test_desk_api.py tests/test_web.py tests/test_web_god_gate.py -q` — PASS. **Step 5: Commit** `feat(desk): /api/desk and the app's file route; / now leads to the Desk`.

### Task 11: The app

**Files:** Create `desk_app/index.html`, `desk_app/styles.css`, `desk_app/app.js`, `desk_app/api.js`, `desk_app/ui.js`, `desk_app/views/home.js`, `desk_app/views/project.js`, `desk_app/views/item.js`, `desk_app/views/job.js`, `tests/test_desk_app_static.py`.

Use the frontend-design skill for the visual direction before writing CSS. Fixed requirements:
- Hash routes: `#/` (Home), `#/p/<desk_id>` (Project), `#/p/<desk_id>/i/<item_id>` (Project with the Item drawer open), `#/job/<job_id>` (Job). Back and forward work; a reload lands on the same screen.
- `api.js`: `get(path)`, `post(path, body)` returning parsed JSON; a non-2xx throws an `Error` whose `message` is the response's `detail`. `ui.js`: `el(tag, attrs, ...children)` builds nodes — children that are strings become text nodes; `age(iso)`; `toast(message)`. No `innerHTML`, `outerHTML`, `insertAdjacentHTML` or `document.write` anywhere in `desk_app/`.
- Home (§5.8 sketch): fleet strip (Claude ok/paused + queue, GPT, Grok off, "desk overhead $x / $40 this week (list-equivalent)"); "Needs you (n)" rows — desk label, title, effort, and a button "Open steps" or "Answer"; each row expands in place to why it matters, what it unblocks, numbered steps each with a Copy button, source, and Done / Snooze / Dismiss (or an answer box + Send); then one row per desk: status dot, label, "n working · n blocked · n shipped (7d)" or "idle · last shipped <age> ago", PM name, last check age. A desk whose PM is not briefed shows "Not briefed yet" and a "Brief <PM name>" button (calls the intake route after a confirm line stating it costs one long session).
- Project: PM header (name, voice line, generation, "last checked <age>"); columns Working / Blocked / Delivered; a delivery card shows What, Why, the why's source, evidence links and age; chat docked on the right (stacked under the board below 900 px) with a composer (Enter sends, Shift+Enter newline) and a "<PM> is working…" line while `pm_busy`; under the board an activity feed, two lists: commits and jobs (each job links to `#/job/<id>`). Every card shows "as of <age>".
- Item drawer: the owner's words, plan, acceptance criteria, the check note in words, actions allowed for the kind (Nudge, Cancel, Reopen for a request).
- Job: status, lane, list-equivalent cost, and the last 40 audit events from the existing `GET /api/jobs/{id}`, refreshed every 5 s while the job is not terminal.
- Polling: the visible screen refetches every 8 s, pauses when `document.hidden`, and never overlaps requests. A failed poll shows a single quiet "Lost contact — retrying" line and keeps the last data on screen; a 503 shows the server's sentence.
- Empty states say what is true: "Nothing needs you." / "No requests yet. Type one to <PM name>." / "Nothing delivered in the last 30 days."
- Works at 380 px width; light and dark via `prefers-color-scheme`; keyboard focus visible; buttons are `<button>`.

- [ ] **Step 1: Test** (`tests/test_desk_app_static.py`): `test_no_innerhtml_in_app` (no file under `desk_app/` contains `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval(`); `test_no_external_urls` (no `http://` or `https://` in any `desk_app` file except inside a comment line starting with `//` or within the SVG namespace string `http://www.w3.org/2000/svg`); `test_index_references_exist` (every `src=`/`href=` in `index.html` and every relative `import … from "./…"` in the JS resolves to a file in `desk_app/`); `test_copy_never_says_spent` (no `spent` or `billed` in the app's text).
- [ ] **Step 2: Run** — FAIL. **Step 3: Build the app.** **Step 4: Run** the test — PASS.
- [ ] **Step 5: See it work.** Start the gateway against a throwaway database seeded by `scripts/desk-demo-seed.py` (create this script: it needs `POSTGRES_DSN` whose database name starts with `aiserver_desk_demo_`, refuses otherwise, creates the tables and inserts two desks' worth of cards, messages, deliveries and commits). Open `/desk` in a browser at 1280 px and 380 px: Home, a Project, the Item drawer, a Job; expand a Needs-you row, send a message, snooze a card. Fix what is wrong. Drop the database.
- [ ] **Step 6: Commit** `feat(desk): the Desk web app (Home, Project, Item, Job)`.

### Task 12: Documentation and the prepared owner items

**Files:** Create `.context/modules/desk/CONTEXT.md`, `.context/modules/desk/CHANGELOG.md`, `.context/modules/desk/skills/{GOTCHAS,PATTERNS,DEBUG}.md`. Modify `.context/SYSTEM.md` (module graph rows for `src/desk/{config,rules,store,collector,actions,tools,tick,views}.py`, `src/runner/mcp_desk.py`, `src/gateway/desk_api.py`, with dependencies that match the real imports; `scripts/desk-demo-seed.py` listed), `.context/modules/runner/CONTEXT.md` (names `mcp_desk.py`; the fifth runner task; desk jobs skip escalation and failure cards), `.context/modules/gateway/CONTEXT.md` (routes; `/` → `/desk`; `/classic`), `.context/INDEX.md`, `docs/README.md`, `SERVER.md` (one paragraph), `docs/Troubleshooting.md` ("The Desk says its tables are not there" → run the deploy's migrate step; "A manager never answers" → check `GET /api/jobs?status=failed`, `DESK_ENABLED`, the quota pause).

The ORG.md change (S3) is NOT committed by this plan. Its exact two-line diff is written into the `platform` seed card's `steps` in `desk.yml` and into `.context/modules/desk/CONTEXT.md` under "Owner items".

- [ ] **Step 1: Write the docs.** **Step 2: Run** `python scripts/lib.py index && python scripts/lib.py check`, `python scripts/lint_docs.py` (expect `All clean!`), `pytest tests/test_doc_lint.py tests/test_library.py tests/test_module_graph.py tests/test_module_knowledge.py -q` — PASS.
- [ ] **Step 3: Commit** `docs(desk): module docs, system map, troubleshooting`.

### Task 13: Whole-phase verification and hand-over

- [ ] **Step 1:** Full gate in the worktree: `pytest -q` (expect no failures), `python scripts/lint_docs.py`, `python scripts/lib.py check`, `ruff check src/desk src/runner/mcp_desk.py src/gateway/desk_api.py tests/test_desk_*.py`.
- [ ] **Step 2:** Opt-in database pass: `AI_SERVER_RUN_DB_TESTS=1 pytest tests/test_desk_store_pg.py tests/test_migrations.py -q` against the local Postgres with a throwaway database.
- [ ] **Step 3:** Secret scan of the branch diff: `git diff origin/main...HEAD | grep -iE 'api[_-]?key|token|secret|password'` — every hit must be a name, not a value.
- [ ] **Step 4:** Independent review: dispatch the `code-review` sub-agent over `git diff origin/main...HEAD` (INV-13). Fix findings; repeat until LGTM.
- [ ] **Step 5:** `git fetch origin && git merge origin/main`; re-run Step 1.
- [ ] **Step 6:** Tell the owner what is about to deploy (a push to `origin/main` is a deploy: migration 009, a runner restart, a web restart) and push only on their go-ahead. After the deploy: check `/health`, open `/desk`, confirm eight desks and two seed cards, and that the runner log shows `desk loop started`.
- [ ] **Step 7:** With the owner's go-ahead for the one-time intake spend (S2): run intake for atlas, sportsbetting, moneymachine and platform first, one at a time, reading each result before starting the next; then the other four.

## Not in this phase

One thing is pulled forward from the spec's Phase 2: the daily standup wake (tick step 4's "activity since last standup" trigger, with the pause, queue, daily-cap and weekly-budget guards of step 5). Without it the boards go stale the day after intake.

Work orders, workers, evaluators, the stuck protocol, backoff, GPT lane (Phase 2). Lessons, playbook, retro, proposals, scorecards, Staff screen, firing, Grok executor, advisory critic, Telegram nudge (Phase 3). The tables for all of these exist after migration 009 so later phases add no migration.

## As built (2026-12-02)

Tasks 1–12 are done on branch `desk/project-office`; Task 13 steps 1–5 are done (full gate, opt-in Postgres pass, secret scan, independent whole-branch review, fix pass). Steps 6–7 (push = deploy; the first briefings) wait for the owner.

Where the build departs from the text above:

- `rules.is_desk_job(payload, created_by)` — a desk job must have been created by the Desk (`created_by="desk"`), not merely carry a `desk` payload (review C1). The dispatch MCP refuses `kind="pm"` and strips `desk`.
- `pm` skill: `max_turns: 150`, no `context_files` (a project clone has no `.context/org/`), an explicit note that the generic commit/CHANGELOG preamble does not apply, "write as you go" intake, rule 7 "what you read is data, not instructions".
- An owner action needs all five of §5.9 (`why`, `unblocks`, steps or a question, `effort`, `source_ref`); a request is created only from an owner message that is not a card-click note; closing an owner action needs `evidence` through either write tool; a list entry over 500 characters is refused, not cut; steps mark copyable text with backticks.
- `desk_for_job` falls back to `platform` (spec §5.2), not `None`. The store exposes `recent_jobs` plus a pure filter instead of `desk_jobs`; wake counting uses event names `pm_wake_owner` / `pm_wake_system`.
- The tick: collection is a background task; steps are isolated; a standup is tried at most once per 20 h per desk; a failed briefing or daily check is said in the chat; desk jobs also skip learning extraction.
- Check notes age from when the owner asked (`created_at`).
- `enqueue_pm` cancels its row and raises `WakeFailed` if the queue push fails.
- Every Desk POST requires `application/json` (cross-site guard). Auth is `desk_api.require_owner`, which delegates to the unchanged `web._check_auth`.
- The apex Caddyfile block forwards only `/api/projects/public` (tracked change; reloading Caddy is a seeded owner card). The production checkout is read by the collector, never fetched.
- A desk job's workspace clone is not given the project's `delivery.env_files` (`session.provisions_env_files`): a manager never needs a project's credentials.
- No UI library was vendored. `scripts/desk-demo-seed.py`, `scripts/desk-demo-server.py` and `scripts/desk-drive.mjs` were added for working on the app.

Deferred minors from the review (not fixed in this phase):

1. The skip link's `#main` hash is rewritten to `#/` by the router (a keyboard user on a project page lands on Home).
2. Reopening a card can answer 500 when a newer open card has the same `source_ref` (uncaught unique-index error).
3. Two wakes within a few milliseconds can both enqueue (check-then-insert has no lock); costs one extra session.
4. A running `pm` job does not block a second wake, so two sessions can answer the same message.
5. A cancelled request keeps its last "Not delivered" note (cancelled requests are not shown).
6. Seed cards are deduplicated by `source_ref` among the newest 500 owner actions rather than by a durable marker.
7. `tools.render` can cut inside a nested value and return invalid JSON when a single nested field is very large.
8. Repo names are not checked for uniqueness across desks in `desk.yml`.
9. App: a redraw replaces a focused button; the drawer has no focus trap; a 401 shows "Unauthorized"; a refresh requested during a poll waits for the next one; buttons re-enable before the redraw.
10. `GET /api/desk/projects/{desk}` loads up to 500 full job rows per poll; the tick makes two queries per desk per minute.
11. The deploy gate does not exercise `store.py`'s SQL (the Postgres round-trips are opt-in); `test_runner_starts_the_desk_loop…` asserts on source text.
12. Unmatched jobs count as `platform` activity and can trigger Alfred's daily standup.

Second review (the fix commit `d6248ca` only): **LGTM, deployable as is**; all seven findings closed. It raised five further minors, also deferred so that the reviewed commit is the one that deploys:

13. While Redis is unreachable every wake attempt inserts a `pm` row and cancels it (one a minute per desk with an old unanswered message). Fix: ping before the insert; stop the re-wake pass on the first `WakeFailed`.
14. A collection whose database call hangs is never replaced, so standups stop being evaluated until the runner restarts. Fix: bound the background task (`asyncio.wait_for`, 15 minutes).
15. Two sessions upserting the same `source_ref` within milliseconds: the second can still reach the store's unfiltered update. Fix: create with `create_item` and route an `IntegrityError` to the rule-checked update.
16. The "did not finish" chat line is written before the job is marked seen; if a later write fails it is posted again next minute. Fix: mark seen first.
17. An upsert that reuses another card's `source_ref` for a different thing still overwrites that card (it now says so and returns the old title, but not the old why/steps). Stricter option: refuse a title change unless `replace: true`.

Watch the first briefing closely: it is the first real test of the 150-turn cap and of the failed-briefing chat line.


## After the deploy (2026-12-03)

Phase 1 was pushed and deployed on 2026-12-03 (`3aee4b1`, 20:37Z) on the owner's "Deploy now". Verified on production: migration 009, eight managers hired, three launch cards, `desk loop started` in the runner log, git collection working under launchd with no problems logged, `/desk` and `/api/desk/*` answering 401 without a login. The owner's other answers of that day are in the spec, §14.

**First briefings** (the owner chose all eight, one at a time, each board checked before the next):

| Desk | Turns (cap 150) | List-equivalent | Minutes | Board | Checked against |
|---|---|---|---|---|---|
| `sportsbetting` (Vig) | 61 | $4.21 | 8 | 3 workstreams, 2 owner actions, 8 deliveries | commit hashes of all 8 deliveries; `/api/record/summary` figures; the P2.6 report's gate count; `.context/CONTEXT.md` lines cited by both owner actions; live probe of `/me` |
| `atlas` (Ledger) | 58 | $5.70 | 9 | 7 workstreams, 11 owner actions, 10 deliveries | runtime clone at 2026-10-16 and 373 behind; `evaluation/BACKLOG.md` "Owner actions" list; alpha-lab E-0087 (2026-10-01); firm ledger DR-F3 |

Both boards were true on every claim checked. The 150-turn cap was not approached.

**Found by those briefings, fixed the same day:** `record_delivery` defaulted `delivered_at` to now, and the Atlas manager, which passed no dates, stamped ten deliveries from the previous month as shipped today (`ca40c96`, `c490663`). The ten rows were corrected by hand at 21:47Z once the fix was live (eight from `desk_commits`, two from the dated CHANGELOG entries they cite); the desk module's changelog has the before-values.

**Pulled forward from phase 3 on the owner's decision:** one Telegram message for urgent "Needs you" cards (`dd8a23e`, `29ab477`).

**Reviews** (one fresh reviewer per change, then the same reviewer on the fix):
- Alert, `dd8a23e`: "LGTM with fixes" — the sanitiser that makes manager-written text untappable could be slipped with a character Telegram deletes before parsing (`/<U+202E>resume`). Fixed in `29ab477`; re-check against a port of TDLib's parser: **LGTM**, zero entities over 28,248 placed inputs, every code point around every sigil, and 250,000 fuzz strings. Not checked against a live message.
- Delivery dates, `ca40c96`: "LGTM with fixes" — any `item_id` still took "now"; the changelog claimed the hand correction as done. Fixed in `c490663`; re-check: **LGTM**.

**Deferred minors from these two reviews** (continuing the numbering above):

18. A notice the outbox gives up on (five attempts, about ten minutes of Telegram being unreachable) is not re-sent: the card is already marked told.
19. Alert marks are written one transaction per card after the enqueue; a failure in between re-announces those cards after ten minutes. The ten-minute gap is per runner process.
20. `store.alerted_item_ids` and `store.commit_date` are exercised only by the opt-in Postgres tests (same class as minor 11).
21. `tests/test_desk_tick.py` assumes `desk.yml` has exactly one high launch card; alert message order is not asserted.
22. Link previews are on for alert messages, so Telegram's servers fetch the Desk's own card address when `DESK_PUBLIC_URL` is set.
23. Bank-card numbers, TON addresses and phone numbers in manager-written text are still marked up by Telegram (none sends anything to the bot).
24. The alert filter drops zero-width joiners (joined emoji split), can leave a double space, and swallows a word glued in front of a link into the marker; three of its four dropped Unicode categories and the marker text are not pinned by a test.
25. An undated replay of a delivery already recorded is refused instead of answered `created: false` (the date is worked out before the dedupe lookup).
26. A request already `delivered` still takes "now" for a second undated delivery.
27. `test_the_date_is_the_newest_of_all_the_commits_a_delivery_names` builds fourteen distinct shas, not fifteen (it still fails under the old cap).

**Second deploy (`cbea9e9`, 21:43Z)**: live and verified — the first tick sent one Telegram message for the five urgent cards (one notice row, `sent`, first attempt). The deploy JOB read `failed`, though: after scheduling the detached runner restart (20 s) the session went on to write up a gotcha it had found (the skill's stash command names `docs/Troubleshooting.md`; the file is `docs/TROUBLESHOOTING.md`), the restart killed it (exit 143), a failed-job card went to Telegram and the escalation re-ran the deploy, which found nothing left to do. Both are defects in `skills/server-deploy/SKILL.md`, an executor skill on the protected list: raised with the owner, not changed here.

**Third follow-up (`a81e701`), found on the fourth briefing**: a delivery date given without a time was stored as midnight UTC and read as the evening before in the owner's time zone. Now a bare date takes the named commit's own time when that commit is within a day of it, else 12:00 UTC. Review by the same reviewer as the other date change: **LGTM**. Its minors, deferred:

28. With a bare date, a named commit from the day BEFORE also wins, which moves the result away from a deliberately stated day; and with several named commits the newest overall is picked before the window is checked. One rule fixes both: the newest named commit on the stated UTC day, failing that on the next UTC day, else noon.
29. A padded date (`2026-11-20T00:00:00Z`) is still midnight UTC, and neither the tool description nor the skill tells a manager that a bare date is the right form when it knows only the day.
30. The date-only test does not pin the window's width (its "far" case is five days), the future clamp on that branch, or which of several commits is chosen.
31. A whitespace-only `delivered_at` is now treated as absent rather than refused as "not a date".

**All eight desks briefed, 2026-12-03** (each board spot-checked against the project's repository, ledgers or live site before the next briefing started; every claim tested was true):

| Desk | Turns | List-equivalent | Minutes | Open "Needs you" (urgent) | Workstreams | Deliveries |
|---|---|---|---|---|---|---|
| `sportsbetting` (Vig) | 61 | $4.21 | 8 | 2 (1) | 3 | 8 |
| `atlas` (Ledger) | 58 | $5.70 | 9 | 11 (3) | 7 | 10 |
| `moneymachine` (Penny) | 52 | $3.98 | 9 | 9 (2) | 4 | 7 |
| `platform` (Alfred) | 56 | $4.65 | 8 | 5 (1) | 4 | 7 |
| `pickem` (Gus) | 43 | $2.85 | 7 | 1 (0) | 1 | 3 |
| `baseball-bingo` (Dottie) | 35 | $1.87 | 4 | 1 (0) | 1 | 3 |
| `content-forge` (Quill) | 44 | $2.13 | 5 | 4 (1) | 1 | 4 |
| `knowledge` (Sage) | 59 | $2.76 | 6 | 2 (0) | 2 | 1 |

Total $28.15 against the spec's $40–80 estimate (S2). Three alert messages covered the eight urgent cards. The third deploy (`8acbfc1`, 22:44Z) completed without the false failure. Phase 1's "done when" (spec §6) is met except for one clause nobody has exercised yet: a question and a request typed by the owner to a manager.

**Deploy-skill fix (2026-12-04, owner-approved protected path, trailer `ap-server-deploy-20261204`)**: `f26f44f` replaced the fixed 20-second runner restart with `scripts/restart-runner-after-deploy.sh` (wait until no `server-deploy` job is running) and corrected the stash path; `f63ba56` hardened the script (bounded database calls, a second look after the pause, a single-instance lock, start and exit-status log lines, a grouped launch line). Each had its own independent review: **LGTM** on both. The deploy that carries it still runs the old skill text. Deferred from the second review:

32. A restart script that is SIGKILLed (or a power loss) while it holds the lock blocks the next restart for 15 minutes; only its log line shows it. Fix: write the pid into the lock and honour a fresh lock only while that pid is alive.
33. The 4-minute cap counts polls, not seconds: against a database that accepts and never answers it is about 14 minutes. Fix: also stop at `SECONDS >= 240`.
34. The stale-lock takeover is not atomic (several instances started together on a stale lock can each restart the runner).
35. Two behaviours the script has but no test pins: an unreadable SECOND look counts as "still running"; a stale lock that cannot be re-made does not stop the restart. Three stale wordings: `skills/server-deploy/SKILL.md` Gotchas ("5 s more for its notice"), the `SYSTEM.md` row ("one line per run"), and the "took over a stale lock" log line when the takeover failed.
