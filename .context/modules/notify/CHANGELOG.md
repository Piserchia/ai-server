# Changelog: notify

<!-- Newest entries at top. Every session that modifies this module appends here. -->

## 2026-12-03 — New ops kind `desk_needs_you` (Project Desk urgent cards)

**Agent task**: Project Desk — the Telegram message for urgent "Needs you" cards, pulled forward from phase 3 on the owner's decision of 2026-12-03.
**Files changed**: `src/notify/outbox.py` — `desk_needs_you` added to `OPS_NOTICE_KINDS` (so it is delivered in both switch positions, like every out-of-band kind). `src/notify/telegram.py` — its header, `✋ needs you`.
**Why**: `ops_alert`'s header reads `🚨 ops`, which is wrong for "a manager needs a decision from you". No schema change: `notice_kind` is a plain `varchar(32)`.
**Side effects**: none for existing kinds. The producer is `src/desk/tick.py`; the body is built by `src/desk/rules.alert_text`.
**Gotchas discovered**: Telegram makes `/commands`, `@names` and addresses in a plain-text message tappable, and a tapped command is sent to the bot as the owner. A producer that puts agent-written text in a notice must neutralise those first, unconditionally after every `/ @ # $ .` (`rules._alert_plain`; see the desk module's GOTCHAS for why a neighbour check is not enough).

## 2026-10-29 — `settings_override` header reads "observed", not "refused" (E1)

**Agent task**: Observability Phase 1 Tier B E1 (independent review finding 2).
**Files changed**: `src/notify/telegram.py` — the `settings_override` ops-notice header is `🛡 settings override observed`. Its only producer is E1's observe arm (D-P1-12), where the job RAN; a refused override never produces a notice — it fails the job with `terminal_reason=provider_refused` and the failed-job card says why.
**Why**: the header must not contradict the event. **Side effects**: none beyond the string.

## 2026-10-22 — Whole-tier review applied: CLI `drain` releases stuck rows; task cards name the task

**Agent task**: whole-tier review of `observability/phase-1` (plan "Whole-tier review applied 2026-10-22").
**Files changed**:
- `src/notify/__main__.py` — `drain` calls `release_stuck_sending()` before `pending_notices` (non-fatal; count or a redacted one-liner to stderr): the manual drain had the bot listener's blind spot for rows left `sending` past their lease.
- `src/notify/outbox.py` — `release_stuck_sending` docstring ("once at startup" → before every drain, bot and CLI).
- `src/notify/telegram.py` — `render_telegram`: `task_*` headers carry `actions.prefix` (`✋ task abcdef12 needs your approval`, `❓ task abcdef12 needs your input …`, `🔀 task abcdef12 — pick one`; headers without the word get ` · task abcdef12`). The legacy renderer wrote `Task <prefix> …` on every card; an outbox card with no thread (owner chat, no reply) was unattributable.
- `tests/test_notify_telegram.py` — `TestCli` autouse fixture stubs `release_stuck_sending`; `test_drain_releases_stuck_sending_rows_before_selecting`, `test_drain_release_failure_is_non_fatal_and_token_free`; `TestRender::test_task_cards_name_the_task` (5) + `test_task_card_without_prefix_keeps_the_plain_header`.
- `.context/modules/notify/CONTEXT.md` — `target=None` → `allowed_chat_ids[0]` only (the quota notices no longer fan out), the release-before-every-drain contract, the task-header shape.
**Why**: review findings (one major shared with the bot, two minors).
**Side effects**: header text of every task card changes (prefix added); `python -m src.notify drain` may print `notify: released N stuck sending row(s)` to stderr.
**Gotchas discovered**: none.

## 2026-10-21 — A7 (docs only): the launchd alerters are the first `python -m src.notify send` callers

**Agent task**: Observability Phase 1 re-cut plan A7 (`docs/superpowers/plans/2026-10-21-observability-phase1-recut.md` §6).
**Files changed**:
- `.context/modules/notify/CONTEXT.md` — the switch paragraph states the A6 default (True) and that the alerter scripts never read it; names the two callers of `send` and their curl fallback. No change to `src/notify/`.

**Why**: `__main__.py`'s docstring already described the `send` contract for bash callers (exit 0 only when delivered); the callers now exist (`scripts/healthcheck-all.sh` `notify_send`, `scripts/schedule-monitor.sh` `send_dm`), recorded in the hosting CHANGELOG.

**Side effects**: none.

**Gotchas discovered**: none.

## 2026-10-21 — A4: module created — outbox rows, Telegram renderer with limits, `python -m src.notify send|drain`

**Agent task**: Observability Phase 1 re-cut plan A4 (`docs/superpowers/plans/2026-10-21-observability-phase1-recut.md` §6; design of record P0 plan Task 5, deltas 1–6 applied).
**Files changed**:
- `src/notify/__init__.py` (new) — re-exports only.
- `src/notify/outbox.py` (new) — `Notice`, the kind vocabulary (`NOTICE_KINDS` = job ∪ task ∪ `OPS_NOTICE_KINDS`), `STATUSES`, `MAX_ATTEMPTS`, `SENDING_LEASE_SECONDS`, `COMPLETION_DM_CHANNELS = (telegram, web, cli)`; pure `should_notify_job`, `lane_label` (the one definition), `build_job_notice` (+ `resolved_provider`/`resolved_model`, plain-text lane header, `[Details]` → `jd:<job8>`), `build_task_notice` (no `rate:` row), `build_ops_notice`, retry math; async `enqueue_notice` (always inserts — never reads the switch), `record_notice`, `pending_notices`, `claim_notice`, `release_stuck_sending`, `mark_sent`, `mark_failed`, `mark_skipped`.
- `src/notify/telegram.py` (new) — `TelegramMessage`, `render_telegram` (4096 / 64-byte / 8-button limits, no `parse_mode`), `fit_text`, `validate_callback`, `build_buttons`, `keyboard_markup` (lazy import), `send_via_bot`, `send_via_http` (+ `transport=` test seam), `TelegramSendError` (the token chokepoint — never `raise_for_status()`).
- `src/notify/__main__.py` (new) — `send` (direct HTTP, then `record_notice(status=sent|failed)`; exit 0 only when delivered) and `drain` (claim → render → send → stamp; mirrors the bot's `legacy_mode` by marking job/task rows `skipped` when `NOTIFY_OUTBOX=0`); `_redact` on everything recorded or printed.
- `tests/test_notify_outbox.py`, `tests/test_notify_telegram.py` (new).

**Why**: spec §3/§9 — one durable outbox with delivery history replaces the in-process `_job_to_chat` dict and the unschema'd `tasks:notify` vocabulary as the record of what the owner was told; a bot restart loses nothing; out-of-band alerters get a shared, token-safe sender.

**Side effects**: none until A5 wires the runner producers and A6 the bot listener. `settings.notify_outbox` ships False (A6 flips it). `src/gateway/jobs.ORIGIN_CHANNELS` gains a consumer (`outbox.COMPLETION_DM_CHANNELS` asserts it is a subset at import).

**Gotchas discovered**: (1) `src/notify/telegram.py` shadows the third-party `telegram` package if `src/notify/` is ever on `sys.path` — keep the `from telegram import …` lazy inside `keyboard_markup`. (2) httpx exception messages embed the request URL, i.e. the bot token: `send_via_http` catches everything and re-raises `TelegramSendError` with the API `description` or the bare exception type name only; `__main__` redacts a second time. (3) A manual `drain` with the switch off must not send job/task rows — the legacy listeners already do — so it marks them `skipped`, exactly like A6's `legacy_mode`.
