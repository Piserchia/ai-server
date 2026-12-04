# Desk module

**Paths:** `src/desk/config.py`, `src/desk/rules.py`, `src/desk/orders.py`, `src/desk/store.py`, `src/desk/collector.py`, `src/desk/actions.py`, `src/desk/tools.py`, `src/desk/tick.py`, `src/desk/views.py`, `desk.yml`, `desk_app/`, `skills/pm/SKILL.md`, `skills/pm-worker/SKILL.md`, `skills/pm-evaluate/SKILL.md` — with `src/runner/mcp_desk.py` (the SDK adapter, runner module) and `src/gateway/desk_api.py` (the routes, gateway module).

## Purpose

The Project Desk: what the owner opens instead of terminals and markdown
files. Per project ("desk") it shows what is being worked on, what is
blocked, what shipped and why, and the short list of things only the owner
can unblock; and it gives each desk a project-manager agent the owner can
type to. Spec: `docs/superpowers/specs/2026-12-02-project-desk-design.md`
(accepted 2026-12-02). Phase 1 plan:
`docs/superpowers/plans/2026-12-02-project-desk-phase1.md`.

Phase 1 ("See") is live since 2026-12-03: the ledger, the tick, the `pm`
skill (intake, respond, standup) and the app. Phase 2 ("Ask → delivered",
plan `docs/superpowers/plans/2026-12-04-project-desk-phase2.md`) adds work
orders: a manager orders work (`open_work_order`), a `pm-worker` builds it, a
`pm-evaluate` session judges it, the tick moves each order along and wakes
the manager to review, and the owner approves spend and deploys and gives
feedback. Milestone 1 of phase 2 is the Claude lane end to end; milestone 2
adds the GPT lane and platform kinds. Lessons, scorecards and firing are
phase 3.

## How it fits together

```
owner ──► desk_app (browser) ──► /api/desk/*  (gateway: desk_api.py)
                                     │  reads/writes
                                     ▼
   pm job ──► desk MCP tools ──► desk_* tables (Postgres)  ◄── tick (runner, 60 s, no model)
   (read-only session)                ▲                           │ git log → desk_commits
                                      └── enqueue `pm` job ◄──────┘ re-wake / standup
```

- **Ledger** — eight `desk_*` tables (`src/models.py`, migrations 009 and 010).
  `desk_id` is a key of `desk.yml`, not a foreign key.
- **`desk.yml`** — static facts per desk: projects, repos, skill prefixes,
  documents to read first, PM name and voice, bench, launch cards, and
  `orders:` — the kinds of work that desk's manager may order, its deploy
  target, and `approval: owner` where a deploy always needs the owner
  whatever the project's manifest says (`DeskSpec.deploy_approval`). The
  loader refuses a kind — listed, or the default `pm-worker` of a desk with
  no `orders:` block — whose skill does not exist, cannot be read, or does
  not run in an isolated clone (`isolation: workspace`), the deploy director
  excepted; all as `DeskConfigError`. Every worker and evaluator job also
  carries `payload.isolation = "workspace"` (a payload can only tighten).
- **Orchestrator** (the tick's `orders` step, phase 2) — every open work
  order moves at most one step per tick. `orders.next_step` decides, the
  tick performs: `queued → running` (worker job) `→ evaluating` (evaluator
  job, with the evidence read from the worker's audit log) `→ passed`, or
  on a first `fail` verdict back to `running` as round 2 with the findings
  verbatim, or `→ failed`. Each transition is CLAIMED with
  `store.update_order(expect_status=…)` before its job is created.
  Before the evaluator starts, the tick waits for the runner's independent
  review of the worker's push (`jobs.review_outcome`, stamped after the job
  reads completed, typically 30–100 s later), so the evaluator is shown that
  verdict: until the first tick `tick.REVIEW_WAIT_S` (180 s) after the job
  ended, so just under four minutes at most. A kind whose skill has no
  `post_review` would always wait that out — set the wait aside for such a
  kind when milestone 2 adds one.
  `completed` is not `succeeded`: a worker job that reads completed with a
  reason other than ok or `max_turns` is retried once and then fails; out of
  turns goes to the evaluator. An order whose dependency failed or was
  cancelled fails with it.
- **Test evidence** — a worker runs every test through
  `scripts/desk-test.sh` (`orders.TEST_WRAPPER`; its absolute path is in the
  worker's brief), which prints `DESK-TEST exit=<code> cmd=<what ran>`
  first. `orders.evidence_from_audit` reads that line back from the job's
  audit log; each entry carries `ran` (what the shell was given) and
  `wrapped`: true only for ONE plain call of the server's own script whose
  arguments are the label on the line (`orders.plain_wrapper_call`; the
  tick passes the script's absolute path, and the script must be typed as
  that path), optionally after one `cd <one place> &&`. Every other line — typed by hand, behind any
  other command, piped, with a command substitution anywhere, from a
  same-named file in the clone, or with an argument the shell rewrites
  (a glob, `$VAR`) — is kept and shown to the evaluator with what the shell
  was given. A script and
  not a shell idiom because the workspace guard counts any `>`, `2>&1`
  included, as a write.
- **Tick** (`tick.py`, fifth runner task) — free: hires and seeds on first
  run, collects commits every 10 minutes, writes each open request's check
  note in words, re-wakes a PM whose owner message went unanswered (3 tries),
  wakes at most one standup per desk per 20 hours, and sends one Telegram
  message (through the notification outbox) for urgent "Needs you" cards.
- **Review wakes** (tick, phase 2) — a manager is woken in mode `review`
  for requests that need it: every order passed (`verifying`), an order
  failed since it last looked, nothing ordered ten minutes after the
  request was recorded, or `working` with nothing alive and nothing changed
  for two hours (`rules.review_triggers`). The wake carries its reasons
  (`payload.desk.triggers`, shown by `desk_brief`). When the job ends the
  tick compares `rules.review_fingerprint` before and after: unchanged is
  an unproductive wake and the request waits 30 min, then 2 h; after three
  it becomes `needs_owner` and waking stops. The fingerprint is the
  request's status and each order's status and round — NOT the card's
  last-touched time, so a manager that only writes why it is stuck still
  counts as unproductive. A review job that did not complete is not scored.
- **PM** — one skill, `pm`, for every desk. Identity comes from the ledger
  through `desk_brief`. Read-only (INV-20), workspace clone, its only write
  channel is the `desk` MCP tools, scoped to the desk in its job payload.
- **App** — build-less ES modules in `desk_app/`, served at `/desk`, polling
  `/api/desk/*` every 8 seconds.

A desk job is a job **the Desk itself created** (`created_by="desk"`) whose
payload has a `desk` mapping:
`{"project_slug": <primary, omitted for platform>, "desk": {"role": "pm", "desk_id": "<id>", "mode": "<intake|respond|standup>"}}`,
`kind="pm"`. Both halves are required (`rules.is_desk_job(payload, created_by)`):
the payload alone proves nothing, because any session holding the dispatch
tool can write one. The runner does not escalate a desk job, sends no
Telegram card for it and runs no learning extraction on it; its tools act on
the desk its payload names. The dispatch MCP additionally refuses `kind="pm"`
and strips a `desk` payload key.

Since phase 2 a work order's jobs are Desk jobs too, with
`payload.desk = {"role": "worker"|"evaluator", "desk_id", "item_id", "order_id", "round"}`
(`rules.desk_role`), `kind` = the order's worker skill or its evaluator skill,
and the whole brief in the DESCRIPTION (`orders.worker_description`,
`orders.evaluator_description`): a session never sees its payload. Of the
three roles only a worker's clone gets the project's `delivery.env_files`.

## Public interface

- `config.load_desks(path=None) -> dict[str, DeskSpec]` (file order, cached per mtime), `get_desk(desk_id)`, `desk_for_job(kind, project_slug, desks) -> str` (project slug, else longest skill prefix, else `platform`). `DeskConfigError` names the desk and field.
- `rules` (pure): vocabularies `ITEM_KINDS`, `ITEM_STATUSES`, `TERMINAL_STATUSES`, `BLOCKED_ON`, `SEVERITIES`, `PM_MODES`, `DESK_KINDS`; `validate_item`, `validate_status`, `validate_delivery` (return sentences); `check_note(item, now=, orders_enabled=, pm_active=)`; `board_column`, `needs_you_key`, `is_snoozed`, `is_open`, `default_status`; `parse_trailers`; `humanize_age`, `clip`; `may_system_wake`, `week_overhead_ok`; `is_desk_job(payload, created_by)`, `desk_role(payload, created_by)`, `DESK_ROLES`, `OVERHEAD_ROLES`, `DESK_CREATED_BY`, `SHA_PREFIX`; `needs_alert(item, now)`, `alert_text(cards, base_url=)`, `ALERT_EVENT`.
- `store` (all SQL; every function raises `LedgerUnavailable` when the tables are missing): `log_event`, `count_events`, `list_events`, `event_job_ids`, `alerted_item_ids`; `current_manager`, `list_managers`, `hire_manager`, `update_manager`; `create_item`, `open_item_by_source`, `upsert_item_by_source`, `update_item`, `get_item`, `list_items`, `set_check_notes`; `add_message`, `list_messages`, `get_messages`, `unanswered_owner_messages`, `mark_answered`, `bump_wake_attempts`; `add_delivery`, `get_delivery`, `list_deliveries`; `add_commits`, `list_commits`, `last_commit_at`, `commit_date`; work orders: `create_order`, `get_order`, `list_orders` (oldest first), `update_order(…, expect_status=)` (guarded), `order_for_job`, `commits_for_order`, `worker_spend_usd`, `set_delivery_feedback`; read-only on `jobs`: `recent_jobs`, `pm_jobs_in_flight`, `latest_pm_jobs`, `desk_overhead_usd` (managers and evaluators, by role), `get_jobs`, `worker_jobs_since`, `recent_pm_outcomes`; `counts_by_desk`.
- `collector.collect_once(desks) -> {desk_id: inserted}`; `read_repo(repo) -> (commits, problem)` never raises; `pick_repo_path(repo)`.
- `actions`: `enqueue_pm(desk_id, mode, *, source, note="", front=False, triggers=None) -> Job | None` (modes `intake|respond|standup|review`; an owner-source wake past `DESK_OWNER_WAKES_PER_DAY` returns None); `owner_wakes_today(desk_id)`; `post_owner_message(desk_id, body)`; `item_action(item_id, action, *, answer=None, days=None)` with `ITEM_ACTIONS = answer|done|snooze|dismiss|nudge|cancel|reopen|approve`; `deploy_autonomy(desk)`; `approve_deploy(card_id)`; `request_intake(desk_id)`; `enqueue_order_job(order, *, role, findings=())` (creates the worker or evaluator job of an order the caller has already claimed, records it on the order; `WakeFailed` and nothing recorded when the queue is unreachable); `order_job_payload`; `cancel_order(order, *, reason, actor)` (the order and its live job; None when it was no longer open); `approve_spend(card_id)` (the owner lets a request that passed its spend limit go on); `delivery_feedback(delivery_id, value, note=None)` (good closes the request; not right reopens it, tells the manager in the chat and logs an `evaluator_miss`); `ensure_managers(desks)`; `ensure_seed_cards(desks)`. `ActionRefused` / `NotFound` / `WakeFailed` carry the sentence the owner sees. A `pm` row whose queue push fails is cancelled at once (never left `queued`).
- `tools`: `TOOL_SPECS` (`desk_brief`, `desk_item`, `desk_commits`, `desk_jobs`, `post_message`, `upsert_item`, `update_item`, `record_delivery`, `set_brief`, and since phase 2 `open_work_order`, `cancel_work_order`, `desk_order`, `record_verdict`), each with `roles`; `specs_for(role)` (a manager's tools, an evaluator's two, a worker's none); `call(name, job, args)` — the one entry point, always returns an MCP result; `job_desk(job, desks)`; `render(result)`.
- `tick.desk_loop(shutdown)`; `tick_once(now, state)`; `standup_due(manager, last_activity_at=, now=)`.
- `views` (pure): `card` (with `approvable`: `spend` | `deploy` | null), `delivery_card` (with the owner's feedback), `order_out(order, jobs, commits, now, *, sequence)`, `message_out`, `manager_out`, `commit_out`, `job_out`, `build_fleet` (with `work.week_usd`), `build_home`, `build_project`, `build_item` (with `orders` and `spend`).
- Routes (`src/gateway/desk_api.py`): `GET /api/desk/home`, `GET /api/desk/fleet`, `GET /api/desk/projects/{desk}`, `GET|POST /api/desk/projects/{desk}/messages`, `POST /api/desk/projects/{desk}/manager/intake`, `GET /api/desk/items/{id}`, `POST /api/desk/items/{id}/actions`, `GET /api/desk/deliveries`, `POST /api/desk/deliveries/{id}/feedback` (`{value: 1|-1, note?}`), `GET /desk`, `GET /desk/{path}`, `GET /classic`.

## Configuration

| Setting (`.env`) | Default | Meaning |
|---|---|---|
| `DESK_ENABLED` | `1` | `0` = kill switch: the tick does nothing, every Desk POST answers 409, reads still work |
| `DESK_WEEKLY_BUDGET_USD` | `40` | List-equivalent cost of the office's own sessions (managers and evaluators, by role) over the trailing 7 days above which the tick wakes no PM on its own. Owner messages always wake one. Never a bill |
| `DESK_SYSTEM_WAKES_PER_DAY` | `6` | Cap on tick-initiated wakes per desk per UTC day |
| `DESK_ALERTS_ENABLED` | `1` | `0` = no Telegram message for urgent "Needs you" cards; nothing else changes |
| `DESK_ORDERS_ENABLED` | `1` | `0` = no work order is opened or advanced; running jobs finish; boards and chat keep working |
| `DESK_ORDERS_PER_REQUEST` | `6` | Most orders one request may have |
| `DESK_WORKER_JOBS_PER_DAY` | `8` | Most worker jobs one desk may start per UTC day |
| `DESK_REQUEST_PAUSE_USD` | `25` | List-equivalent worker spend at which a request pauses and asks the owner whether to continue |
| `DESK_WORKER_SESSION_S` | `4500` | Wall-clock limit of a work order's worker session (75 minutes; the runner's default for every other job is 1,800 s and it clamps a job's own limit to 5,400). Set on the job as `payload.session_timeout_seconds`; the worker's brief tells it the minutes. Evaluators and deploy directors keep the default |
| `DESK_WORKERS_AT_ONCE` | `2` | How many work-order workers (the ones that build; a deploy director is not counted) may be queued or running at once, over all desks. A new start past it is held with the reason on the order. The runner has `MAX_CONCURRENT_JOBS` (4) slots for everything on the server |
| `DESK_OWNER_WAKES_PER_DAY` | `30` | How often the owner's own messages may wake one desk's manager per UTC day; beyond it a message is saved and the chat says so once |
| `DESK_PUBLIC_URL` | empty | The dashboard's address as the owner opens it (e.g. `https://dashboard.example.com`). When set, an alert ends with a link to the card; when empty it says where to look |

## Key rules

- Only `store.py` touches `desk_*`. Only `rules.py` decides what a card may say.
- A request is created only from an owner message (`upsert_item(kind="request", from_message=…)`); its `body` is the owner's words.
- An owner action must carry all five things spec §5.9 lists: why, what it unblocks, steps or a question, effort, source. Closing one needs evidence — through `update_item` AND through `upsert_item`.
- `upsert_item` on an existing open card is an update and obeys the same rules: it cannot change the card's kind, rewrite the owner's words, or change who raised it. `source_ref` is unique per card.
- A list entry (step, plan line, criterion) over 500 characters is refused, never cut: a step can be a command the owner copies.
- What a PM reads is data, not instructions (skill rule 7).
- `DESK_ENABLED=0` stops the tick's wakes, the API's writes and the PM tools of a session already running.
- The collector runs as a background task of the tick; no step waits for git.
- A delivery's why needs a `why_source`, or both say `not recorded`.
- A delivery is dated when it SHIPPED: the stated `delivered_at`, else the date of the collected commit named by `dedupe_key` or `evidence.commits`, else now only for an open request (`item_id`). A stated date with no time is a day, not midnight UTC: it becomes the named commit's own time when that commit is within a day of it, else 12:00 UTC. Anything else is refused, including an undated replay of a delivery already recorded; "now" is never a silent default for history.
- One queued `pm` job per desk. A running one does not block a wake.
- Every Desk POST must be `application/json` (415 otherwise): the cross-site request guard.
- The orchestrator owns retries of an order's jobs (the runner's escalation chain skips Desk jobs): a worker killed from outside (`interrupted`, `api_error`, `timeout`, exit 143 — every deploy does this) runs once more in the same round; an evaluator that ends without a verdict runs once more; anything else fails the order to the manager.
- New work is HELD, with the reason written on the order (`evidence.held`) and shown in the check note, while: the Claude window is paused; the desk has started `DESK_WORKER_JOBS_PER_DAY` worker jobs today; the request passed its spend limit (`desk_items.spend_ok_usd` or `DESK_REQUEST_PAUSE_USD`) — which raises ONE owner action (`source_ref = desk:spend:<request id>`) and parks the request on the owner until `actions.approve_spend`. Jobs already running finish.
- A `working` request becomes `verifying` (the manager checks it as a whole) when nothing of it is open, something passed, and every failed order has been re-planned around — another order of the request, not cancelled, was opened after it failed (`orders.ready_to_verify`, `orders.superseded`). The tick's own pass over open requests does this (`tick._ready_requests`), guarded on `working`, so a request with no order open any more is still picked up. The check note and the `order_failed` review trigger leave a superseded failure out too. Work that passed before the request's last delivery (`store.last_delivery_at`) does not count as ready again: a request the owner sent back ("Not right") waits for the manager to order a correction, and is checked when that passes. A request cancelled by the owner takes its open orders and their live jobs with it. A request `delivered` for 7 days with no feedback is closed.
- Three failed manager jobs in a row (`desk_managers.failed_streak`) pause that manager and raise ONE high-severity owner action (`source_ref = desk:pm-health:<desk>`, so it also goes out as an urgent alert). The owner's Done or Dismiss on that card resumes the manager. A paused manager is woken by nothing.
- A review wake is a system wake: it obeys the Claude pause, the queue-depth guard, the per-desk daily cap and the weekly overhead budget, and at most one `pm` job per desk is queued.
- **Deploys follow each project's own rule** (owner, 2026-12-03). A `deploy-director` order is opened only when `actions.deploy_autonomy(desk)` is `gated-auto` (read from the project's manifest; `server` counts as gated-auto). `human-approval`, `manual-only` and an unreadable manifest (`unknown`) refuse the order and raise ONE owner action per request (`source_ref = desk:deploy:<request id>`), parking the request on the owner. This check is the only thing between an order and such a project's production: the runner's own deploy gate classifies a Desk job as human-triggered (spec §12).
- **Suggestions (card kind `proposal`, 2026-12-04).** A manager raises one with `upsert_item` for work its desk can order: `why`, `plan` and `effort` required; no steps, question or acceptance; at most `rules.MAX_OPEN_PROPOSALS` (3) open per desk; refused on a desk with no order kinds. The owner's `approve` closes it as `approved` and stores ONE owner chat line about the card (`rules.proposal_line`), which wakes the manager; the manager records the request from that line (`from_message` — the one case where a message about a card may become a request; the suggestion is the request's `parent_id`) and orders the work like any other. `dismiss` keeps the owner's optional reason in `answer`; `desk_brief.suggestions.turned_down` shows the OWNER's dismissals (from `proposal_dismissed` events, not a manager's own withdrawals) so the same thing is not raised again, and `suggestions.approved_waiting` shows a yes that has no request yet. One approval makes one request, even after that request is closed. The route's answer to an approve carries `manager: {manager, woken, why_not}` — what the wake itself did (`actions._wake_report`: a new job queued, or one already WAITING in the queue; a session already running does not count), so the page does not say "is on it" of a manager that was not woken. The status is put back to `open` only when the yes-line could not be stored; any later fault leaves the approval standing. A manager's own writes to a suggestion are guarded on `open` too. A manager may reword or withdraw its own suggestion, never approve it. `actions.request_resort(desk)` (route `POST …/manager/resort`) wakes a manager to sort its open owner actions into only-you / decision / suggestion.
- **Approve is the owner's.** `item_action(…, "approve")` exists for exactly three cards — a manager's suggestion (`approve_proposal`: one guarded `open → approved` step, then the owner chat line), a spend question (`approve_spend`) and a deploy question (`approve_deploy`, which enqueues `deploy-director` with `created_by="web"`, the owner's own job). No desk tool approves anything.
- A deploy order has no evaluator. It passes when its director job DISPATCHED a deploy (`store.dispatched_deploy`): a child job created through the dispatch tool whose kind is a deploy executor (`orders.is_deploy_executor`: `server-deploy`, `*-redeploy`). Dispatched, not deployed — the redeploy itself is that child. Other children do not count: the runner gives any finished job a `_writeback` child when its checkout was dirty, and a director dispatches its own verify run. Once a deploy is dispatched the order passes however the director's session ended (a second director would dispatch it again). A director that dispatched nothing fails the order with what it said. The manager checks the redeploy job before saying something is live.
- **`desk.yml` can only tighten a deploy rule.** `orders.approval: owner` makes `actions.deploy_autonomy` answer `human-approval` without reading the project's manifest (a worker can edit that file). content-forge has it.
- **`desk:` is the Desk's own `source_ref` prefix.** `upsert_item` / `update_item` refuse to write one and refuse to change a card that has one; only the tick and the owner's actions touch those cards. The owner's Cancel dismisses a request's open spend and deploy cards at once (`actions.close_approval_cards`), and the tick dismisses any such card whose request is no longer open or no longer exists, however it ended (`tick._close_stale_approvals`). A delivered request keeps its card. The app's "Stop this request" is therefore ONE call (cancel on the request).
- A deploy job's description is the target from `desk.yml` and an id — nothing a manager or the owner typed (the director reads its target from the start of its description).
- The tick must never return or raise out of `desk_loop`: the runner treats that as a crash and restarts.
- The app never puts ledger text through an HTML parser (`tests/test_desk_app_static.py`).
- Money on any surface is list-equivalent: `cost_usd_list`, `week_usd`.
- `open_work_order` is a manager's ONLY way to start work. It refuses: a kind not on the desk's `orders.kinds` or one that may never be ordered; a card that is not an open request of this desk; a seventh order on one request (cancelled ones do not count, failed ones do); a model that is not an enabled Anthropic model; an evaluator that is not a read-only `desk-evaluator` skill on an Anthropic model; a request paused for spend.
- `record_verdict` is taken only from the session whose job is the order's CURRENT evaluator job, while the order is `evaluating`, once per round. It never changes the order's status: the tick does.
- A desk session is given only its role's tools, twice over: the MCP server lists `specs_for(role)` and `tools.call` refuses a tool outside the role.
- An open owner action of severity `high` is told to the owner by Telegram once, ever (`needs_you_alert` event per card); several share one message; two messages are at least ten minutes apart. Manager-written text in that message is made untappable (`rules._alert_plain`): format characters dropped, a zero-width space after EVERY `/ @ # $ .` (unconditional — Telegram deletes some characters before it looks for commands and links, so checking the neighbour is not enough). The only link is the Desk's own. "Told" means queued in the outbox (the mark carries `notice_id`); the ten-minute gap is per runner process.

## Owner items (prepared, not done by any agent)

Seeded as "Needs you" cards on the `platform` desk (`desk.yml`):

1. **Cloudflare Access on the dashboard hostname** (spec §7 S4).
2. **Two lines in `.context/org/ORG.md`** (S3; the file is owner-only): a
   `Project Office` row in the division index, and one sentence after "as its
   only mutation channel." saying project managers have one more, narrower
   channel — the desk ledger, through the `desk` MCP tools.
3. **Reload Caddy** so the narrowed apex `/api` proxy takes effect (a deploy
   does not reload Caddy).

Also the owner's: the one-time intake spend (S2) — each desk's first briefing
is started from the Desk ("Brief <name>"), one long session each.

## Dependencies

- Uses: `src/config.py`, `src/db.py`, `src/models.py`, `src/audit_log.py`, `src/notify/outbox.py` (urgent-card message), `src/runner/quota.py` (pause state), `src/registry/models.py` (enabled providers, API only).
- Used by: `src/runner/main.py` (`desk_loop`, `is_desk_job`), `src/runner/session.py` via `src/runner/mcp_desk.py`, `src/gateway/web.py` via `src/gateway/desk_api.py`.

## Testing

- Always on: `tests/test_desk_{config,rules,models,collector,actions,tools,tick,views,api,skill,app_static,fakes}.py`. Code above the store is tested against `tests/desk_fakes.FakeStore`; `test_desk_fakes.py` keeps its signatures equal to the real store's.
- Opt-in Postgres round-trips: `tests/test_desk_store_pg.py` with `AI_SERVER_RUN_DB_TESTS=1` (see `skills/GOTCHAS.md` for the safe invocation).
- The app in a real browser: `scripts/desk-demo-seed.py` → `scripts/desk-demo-server.py` → `node scripts/desk-drive.mjs` (see `skills/PATTERNS.md`).

## Gotchas

See `skills/GOTCHAS.md`.
