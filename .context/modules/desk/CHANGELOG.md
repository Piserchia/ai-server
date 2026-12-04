# Changelog: desk

<!-- Newest entries at top. Every session that modifies this module appends here. -->

## 2026-12-04 — a request the owner sent back is not re-checked until a correction passes

**Agent task**: Project Desk — the reviewer's follow-ups to the "ready to check" fix (`f0999c9`, cleared LGTM).
**Files changed**: `src/desk/orders.py` (`ready_to_verify(orders, delivered_at=)`), `src/desk/rules.py` (`superseded` moved here; `review_triggers` leaves a superseded failure out of `order_failed`), `src/desk/store.py` (`last_delivery_at`), `src/desk/tick.py` (`_ready_requests` passes the last delivery), tests.
**Why**: the new pass looks at every `working` request each tick, so a request reopened by the owner's "Not right" — its old orders all passed — was moved straight back to `verifying`: a "did I deliver?" wake for work the owner had just rejected.
**Side effects**: none for a request that was never delivered.
**Gotchas discovered**: a status of `working` does not say why the request is working; "all its orders passed" must be read against what was already delivered.

## 2026-12-04 — a request whose re-planned orders all passed is checked, despite the failure they replaced

**Agent task**: Project Desk — a finding from the second real request on production (the Props stale-player guard).
**Files changed**: `src/desk/orders.py` (`superseded`, `ready_to_verify`; `order_note` leaves a superseded failure out), `src/desk/tick.py` (`_ready_requests`, its own pass over open requests, replaces the check at the end of `_advance_orders`; summary key `verifying`), tests.
**Why**: order 1 of that request failed (two timeouts); the manager re-planned it as two new orders; both passed at 18:40 EST — and the request stayed `working` with the note "order 1 failed", because "every order has passed" counted the failure the manager had already re-planned around. Nothing would have woken the manager to deliver until the two-hour stalled trigger. And once no order was open, the step that advances open orders never looked at the request again.
**Side effects**: a request left `working` by the old rule is moved to `verifying` on the first tick after this deploys.
**Gotchas discovered**: "all orders passed" is not a property of the list of orders; a manager's re-plan leaves the failed order in the list for good (a failed order is terminal and is not cancelled).

## 2026-12-04 — Suggestions: the reviewer's "take next" list; at most two workers at once

**Agent task**: plan `2026-12-04-project-desk-suggestions-and-live-chat`, task A6 — the reviewer cleared `d01df74..cc7b1b6` ("LGTM") and listed what to fix next; one item was a fault the first fix had introduced.
**Files changed**: `src/desk/actions.py` (`approve_proposal` puts the card back ONLY when the yes-line could not be stored — any later fault leaves the approval standing; `_wake_for_owner` / `_wake_report` replace `manager_awake`: the report is what the wake did; `item_action(report=)`; a worker's session seconds and minutes are the clamped ones), `src/desk/tools.py` (a suggestion with a request cannot get a second from another line; a manager's write to a suggestion is guarded on `open`), `src/desk/tick.py` (a retried fix round keeps the evaluator's findings; at most `DESK_WORKERS_AT_ONCE` builders in flight; a manager session that ran out of turns is said in the chat for a briefing, a daily check, a request check and a re-sort), `src/desk/store.py` (`workers_in_flight`), `src/desk/rules.py` (`worker_session_seconds`, the two bounds), `src/desk/orders.py` (wording), `src/config.py` (`desk_workers_at_once = 2`), `src/gateway/desk_api.py`, `desk_app/views/cards.js`, `.env.example`, tests.
**Why**: the put-back fired on any error after the line was already in the chat, leaving an OPEN card beside a stored yes — a second press then made a second line and a second request (worse than before the fix). "Is on it" was inferred from any manager job in flight, including one that had already read its brief. With 75-minute workers, four independent orders could hold all four runner slots.
**Side effects**: a third builder waits ("2 workers are already running…") until one ends; retries and deploy orders are never held by that rule.
**Gotchas discovered**: the runner records a session that ran out of turns after writing any text as `completed` with `terminal_reason = max_turns` — "completed" is not "finished" for a manager either. An undo after a multi-step action must name the one step it undoes.

## 2026-12-04 — a worker gets 75 minutes, knows it, and a retry knows what stopped the first attempt

**Agent task**: Project Desk — a finding from the second real request on production (the Props stale-player guard, sent 17:16 EST).
**Files changed**: `src/config.py` (`desk_worker_session_s = 4500`), `src/desk/actions.py` (a worker job's `payload.session_timeout_seconds`; `enqueue_order_job(earlier=)`), `src/desk/orders.py` (`worker_description(minutes=, earlier=)`: the time budget and "An earlier attempt at this round did not finish"), `src/desk/tick.py` (a retried worker is given the step's reason), `skills/pm-worker/SKILL.md` ("Leave time to push"), `.env.example`, tests.
**Why**: the first worker built the guard, ran the whole Props suite green through the wrapper (4.5 minutes) and was reading its diff for the review when the runner's 30-minute session limit killed it at 17:50:59 — nothing pushed, the clone deleted. The orchestrator's one retry then started from the same brief, blind to what had happened.
**Side effects**: a worker session may now hold a runner slot for up to 75 minutes. Review-before-push is unchanged on purpose: pushing first would put unreviewed code straight into the served checkout of an in-place project.
**Gotchas discovered**: `settings.session_timeout_seconds` (1,800 s) applies to EVERY session unless the job's payload carries `session_timeout_seconds` (clamped to [60, 5400] by `runner.session.resolve_session_timeout`). A fresh clone of a Python project costs minutes before any work starts (virtualenv, first full test run).

## 2026-12-04 — Suggestions: the review's fixes (approve is one guarded step, and says the truth)

**Agent task**: plan `2026-12-04-project-desk-suggestions-and-live-chat`, task A6 — a fresh reviewer read `d01df74..0e04317`: "NOT YET", two must-fixes in the owner's Approve path.
**Files changed**: `src/desk/store.py` (`update_item(expect_status=)`: compare-and-set), `src/desk/actions.py` (`approve_proposal`: desk checked first, guarded `open → approved`, the line built from the card as approved, the status put back if the line cannot be stored (made exact in the next entry); `manager_awake` (replaced by `_wake_report` in the next entry); a re-sort at the day's wake limit says why), `src/gateway/desk_api.py` (approving a suggestion returns `manager: {manager, woken, why_not}`), `desk_app/ui.js` (`act` can word its toast from the result), `desk_app/views/cards.js` (`approvedWords`), `desk_app/views/home.js` (a project row shows its suggestion count), `src/desk/tools.py` (one approval makes one request even after that request is closed; the suggestion link cannot be overridden by `parent_id`; `_suggestions_brief`: `approved_waiting`, and `turned_down` from the owner's `proposal_dismissed` events only), `src/desk/rules.py` (`proposal_line` drops invisible characters), `src/desk/tick.py` (a re-sort that died is said in the chat), `skills/pm/SKILL.md`, tests.
**Why**: (M1) two Approve presses whose reads both landed before either write produced two owner lines and two requests from one suggestion, and a withdrawal or reword in that gap was overwritten or made the approval unusable; the in-memory test store hid it because it mutates rows in place. (M2) with a paused manager, Approve answered "Approved. Ledger is on it." while nothing was enqueued.
**Side effects**: `store.update_item` has a new optional keyword; every existing caller is unchanged.
**Gotchas discovered**: a card whose status change mints authority needs the same compare-and-set orders already had (`update_order(expect_status=)`); "read, check, write" is only safe behind one. The test double returns the stored object, so a stale-read test must hand out copies (`_stale` in `tests/test_desk_actions.py`, `_detach` in `tests/test_desk_tick.py`).

## 2026-12-04 — Suggestions, task A5: managers suggest work and re-sort their boards

**Agent task**: plan `2026-12-04-project-desk-suggestions-and-live-chat`, task A5.
**Files changed**: `skills/pm/SKILL.md` (sections "Suggesting work" and "Re-sorting the board"; `respond` handles "Approved suggestion: …" and a re-sort; `standup` suggests within the cap), `src/desk/rules.py` (`RESORT_TRIGGER`, `RESORT_NOTE`), `src/desk/actions.py` (`request_resort`), `src/gateway/desk_api.py` (`POST /api/desk/projects/{desk}/manager/resort`), `desk_app/views/project.js` (a quiet "Have <manager> re-sort these" button under Needs you), tests.
**Why**: every card on the Desk was written when managers could only report, so each read as a chore for the owner. A re-sort makes each open owner action exactly one of: only the owner can do it (kept), a decision (a one-line question), or work the desk can do itself (a suggestion replaces it).
**Side effects**: a re-sort is an ordinary `respond` wake on the manager's own model with `payload.desk.triggers = [{"why": "resort"}]`; it counts as an owner wake.
**Gotchas discovered**: none.

## 2026-12-04 — Suggestions, task A4: suggestions on the Desk

**Agent task**: plan `2026-12-04-project-desk-suggestions-and-live-chat`, task A4.
**Files changed**: `src/desk/views.py` (`suggestion_card`; `build_project.suggests` is the desk's open proposals; `build_home(suggestions=)` adds `suggests` and a per-desk count), `src/gateway/desk_api.py` (home passes the open proposals), `desk_app/views/cards.js` (`suggestionList`: Approve, and Dismiss with an optional "Why not?"), `desk_app/views/home.js` and `project.js` (a suggestions section), `desk_app/styles.css`, `scripts/desk-demo-seed.py` (two suggestions), `scripts/desk-drive.mjs` (approve one, dismiss one with a reason, the chat line), tests.
**Why**: the owner sees what a manager offers to do, why, how and how big, and answers with one button.
**Side effects**: the home and project payloads' `suggests` is no longer always empty. Verified in headless Chrome: 51 checks.
**Gotchas discovered**: none.

## 2026-12-04 — Suggestions, task A3: the owner approves or dismisses a suggestion

**Agent task**: plan `2026-12-04-project-desk-suggestions-and-live-chat`, task A3.
**Files changed**: `src/desk/actions.py` (`approve_proposal`; `item_action` accepts `approve` and `dismiss` on a proposal, a dismissal keeps the owner's optional reason in `answer` and logs `proposal_dismissed`), `src/desk/tools.py` (a request may be recorded from the owner chat line an approval stored — the one exception to "a note about a card is not a request" — with the suggestion as its `parent_id`; `desk_brief.suggestions.turned_down`), tests.
**Why**: Approve must cost the owner one click and give the manager no new power: the yes is one owner chat line about that card, the manager is woken at the front of the queue, and it records the request and orders the work through the same tools, caps and checks as a typed request.
**Side effects**: none for existing cards. Approving while the manager is paused or past its daily wake limit still stores the line; it is read at the next wake.
**Gotchas discovered**: `upsert_item(kind="request")` refuses a `from_message` that is about a card; the approval line is about the suggestion card, so that rule needed its one exception — and it checks that the card is an APPROVED proposal of this desk and that the line is exactly `rules.proposal_line(card)`.

## 2026-12-04 — Suggestions, task A2: a manager can suggest work

**Agent task**: plan `2026-12-04-project-desk-suggestions-and-live-chat`, task A2.
**Files changed**: `src/desk/tools.py` (`PM_ITEM_KINDS` gains `proposal`; `upsert_item` refuses a suggestion on a desk that cannot order work, a status other than open, and a fourth open one; `_check_proposal_change` — reword while open, withdraw with evidence, never approve, a closed one stays closed; `desk_brief.suggestions`; the tool's description), `tests/test_desk_tools.py`.
**Why**: the owner's decision of 2026-12-04: managers propose what they can do themselves; the owner approves.
**Side effects**: a manager's brief has one more key, `suggestions` (`open`, `cap`). The managers are not told to use the new kind until task A5's skill change, and the owner cannot approve one until task A3.
**Gotchas discovered**: none.

## 2026-12-04 — Suggestions, task A1: rules for suggestion cards

**Agent task**: plan `2026-12-04-project-desk-suggestions-and-live-chat`, task A1.
**Files changed**: `src/desk/rules.py` (`MAX_OPEN_PROPOSALS = 3`, `APPROVED_PREFIX`, `proposal_line`, `validate_item("proposal")`: why, plan and effort required; steps, question, acceptance and blocked_on refused), `tests/test_desk_rules.py`.
**Why**: the owner asked (2026-12-04) that managers propose work for approval instead of handing over chores. A suggestion is work the desk would do itself — not a chore (steps), a decision (question) or yet a request (acceptance).
**Side effects**: none yet; no tool can create a proposal until task A2.
**Gotchas discovered**: none.

## 2026-12-04 — the evaluator waits about three minutes at most for the second code review of a worker's push

**Agent task**: Project Desk phase 2 — a finding from the first real work order on production.
**Files changed**: `src/desk/tick.py` (`REVIEW_WAIT_S`, `_review_pending`; `_advance_orders` skips starting the evaluator while it is true), `tests/test_desk_tick.py`.
**Why**: the worker's job read `completed` at 14:19:57, the tick started the evaluator at 14:19:59, and the runner's independent review of the push stamped "LGTM" about half a minute later. The evaluator was told "Second code review of its push: not reviewed yet". Had that review found a problem, the evaluator would not have seen it.
**Side effects**: when the review stamps nothing (it is skipped when there is no diff, and can time out) an order moves from built to being checked at the first tick 180 s after the worker ended — just under four minutes at most.
**Gotchas discovered**: `jobs.review_outcome` is written AFTER `status = completed` (`runner.main._maybe_review` never re-statuses a job), so "completed" does not mean "reviewed".

## 2026-12-04 — the test wrapper's path is compared as typed

**Agent task**: Project Desk phase 2 — the one non-blocking finding of the reviewer's last check before the milestone 1 push.
**Files changed**: `src/desk/orders.py` (`plain_wrapper_call`: no `~` expansion on the script token), tests, this module's `CONTEXT.md`, the plan.
**Why**: the lexer removes quotes, so a quoted `~/…/scripts/desk-test.sh` — which a shell runs as a folder called `~` in the worker's clone — was expanded to the server's path and counted as the real wrapper.
**Side effects**: a worker that types the wrapper as `~/…` (not how the brief gives it) gets a line shown as its claim.
**Gotchas discovered**: none.

## 2026-12-04 — Phase 2, milestone 1: two hardenings from the reviewer's third look

**Agent task**: Project Desk phase 2, plan task 12 — the reviewer cleared `38629a5..97ca658` ("LGTM") and suggested two small changes to `orders.plain_wrapper_call`.
**Files changed**: `src/desk/orders.py` (`plain_wrapper_call`: a command with a backtick or `$(` is never a plain call; one leading `cd <literal place> &&` is accepted; a leading `~/` is compared as the shell expands it), `scripts/desk-test.sh` (`${BASH:-bash}` for the shell-line branch), `skills/pm-worker/SKILL.md` (no `| tail` / `| head`), `.context/SYSTEM.md` (store ↔ orders), the plan, tests.
**Why**: a command substitution runs before the wrapper and can print a forged line first, with a label made to match; and 71% of the test commands real workers wrote in recent production workspace sessions start with `cd …`, which would all have read as "the worker's claim".
**Side effects**: none beyond which lines count as evidence.
**Gotchas discovered**: a lexer does not see every place a shell runs a substitution (a backtick after a mid-word `#` is a comment to `shlex` and code to bash), so that check is on the raw text.

## 2026-12-04 — Phase 2, milestone 1: the reviewer's second look

**Agent task**: Project Desk phase 2, plan task 12 — the reviewer re-checked the fix pass (`5e8a16e..6eb19ac`) and answered "NOT YET": two must-fixes, both in code that pass had added.
**Files changed**: `src/desk/store.py` (`dispatched_deploy` replaces `has_child_job`), `src/desk/orders.py` (`is_deploy_executor`; `next_step` passes a deploy order once a deploy is dispatched, however the director ended; `plain_wrapper_call`, `evidence_from_audit(events, wrapper=)`), `src/desk/tick.py` (asks about a failed director too; same-tick cascade; `_close_stale_approvals` and the `cards_closed` summary key; a non-mapping job result), `src/desk/config.py` (`_check_kinds`: the default kind is checked, a corrupt skill file is a `DeskConfigError`), `src/desk/actions.py` (`payload.isolation = "workspace"` on worker and evaluator jobs), `desk_app/views/cards.js` ("Stop this request" is one call), `scripts/desk-test.sh` (`pipefail` for a shell line, `VAR=value` in front, a bare shell word refused), the worker and evaluator skills, `scripts/desk-demo-seed.py` + `scripts/desk-drive.mjs` (a spend question; the driver clicks Stop), tests.
**Why**: (1) "the director's job has a child" was true of the runner's own `_writeback` clean-up job and of the director's verify run, so a deploy order could still pass with nothing dispatched; on production 2 of the last 21 director jobs had such a child. (2) the server now closes approval cards with their request, and the app dismissed the card a second time and showed the 400 as an error.
**Side effects**: a deploy order whose director died AFTER dispatching now passes instead of starting a second director. Approval cards of a request that is closed or gone are dismissed by the tick within a minute (event `approval_card_closed`). A `DESK-TEST` line counts as evidence only from one plain call of the server's own script.
**Gotchas discovered**: any finished job can have a `_writeback` child (`runner.main._verify_writeback`, `created_by = writeback:<id>`); "has a child job" never means "dispatched something". The wrapper's own path is under the production checkout, so the workspace guard denies a call that also contains `git …`, `cp`, `rm` or any `>`, even inside the quoted line.

## 2026-12-04 — Phase 2, milestone 1: the review's fixes

**Agent task**: Project Desk phase 2, plan task 12 — the one fix pass after the whole-branch review ("LGTM with fixes": F1–F4 must fix, F5 fix or accept).
**Files changed**: `src/desk/rules.py` (`review_fingerprint` without the card's last-touched time; `approved` is an owner-action status; `RESERVED_SOURCE_PREFIX`, `is_reserved_source`, `is_approval_source`), `src/desk/orders.py` (`next_step`: completed is not succeeded, a deploy order needs `deploy_dispatched`, a failed dependency fails the order; `TEST_WRAPPER` + `test_command` replace the shell idiom; `evidence_from_audit` adds `ran` and `wrapped`; `deploy_description` without a title; the cap sentence), `src/desk/config.py` + `desk.yml` (`orders.approval`, `DeskSpec.deploy_approval`; a kind must be a `workspace`-isolated skill; the knowledge desk orders `pm-worker` only; content-forge is `approval: owner`), `src/desk/actions.py` (`close_approval_cards`; the desk's own deploy rule first; Dismiss on the health card resumes; the wrapper path in a worker's brief), `src/desk/tools.py` (the `desk:` prefix is refused on write and on rewrite), `src/desk/store.py` (`has_child_job`; a never-started cancelled row is not a job the desk ran), `src/desk/tick.py` (re-reads the order before deciding "no verdict" and the card before `verifying`; an evaluator retry writes no evidence back; a failed review job is not scored; a standup is suppressed only by a standup; `busy()`), `scripts/desk-test.sh` (new), the three skills, tests.
**Why**: F1 — the skill tells a manager with nothing to change to write why in `blocked_reason`; that touched the card, which reset the three-strikes count, so the same request could wake its manager for ever. F2 — `research-report` and `research-deep` run with no clone and no guard hooks, and a manager's free-text brief could start one. F3 — the runner records some dead sessions as `completed`; a deploy director that stopped at its preflight also completes. F4 — an order waiting on a failed order counted as alive for ever. F5 — a worker can edit the manifest its own deploy is checked against.
**Side effects**: the knowledge desk can no longer order `research-report` / `research-deep` (plan task 14 must make them workspace-isolated first). A deploy order whose director dispatched nothing now FAILS with the director's own summary. A worker's test evidence comes from `scripts/desk-test.sh`; a `DESK-TEST` line typed by hand is still recorded but shown to the evaluator as the worker's claim.
**Gotchas discovered**: the workspace guard's write pattern (`>{1,2}\s*\S`) matches `2>&1`, so ANY redirection in a command that also names a path under the production checkout is denied — the first rewrite of the test idiom (no file, but `2>&1`) was still refused; checked against the real guard in `tests/test_desk_test_script.py`. The fake store mutates rows in place while the real one returns fresh objects: `_detach` in `tests/test_desk_tick.py` makes the fake hand out copies, and two stale-read bugs only showed under it.

## 2026-12-04 — Phase 2, task 12: documentation for milestone 1

**Agent task**: Project Desk phase 2, plan task 12, step 1.
**Files changed**: this module's `CONTEXT.md` (what exists now) and `skills/DEBUG.md` (first checks for a work order), `.context/modules/db/CONTEXT.md` (migrations 009 and 010 in the list), `docs/TROUBLESHOOTING.md` (a request that says "working" with nothing running), `SERVER.md`.
**Why**: milestone 1 is about to be reviewed as a whole and deployed.
**Side effects**: none.
**Gotchas discovered**: none.

## 2026-12-04 — Phase 2, task 11: work orders, Approve and feedback in the app

**Agent task**: Project Desk phase 2, plan task 11.
**Files changed**: `src/desk/views.py` (`order_out`, `card.approvable`, `build_item(orders=, spend=)`, `build_fleet(work_week_usd=)`, feedback on `delivery_card`), `src/desk/store.py` (`desk_work_usd`), `src/desk/actions.py` (`delivery_feedback`), `src/gateway/desk_api.py` (the card route carries orders and cost; `POST /api/desk/deliveries/{id}/feedback`; requested work in the fleet), `desk_app/views/cards.js` (Approve and "Stop this request" on the two approval cards; Good / Not right on a delivery), `desk_app/views/item.js` (the work-order timeline and the request's cost against its limit), `desk_app/views/project.js`, `desk_app/app.js`, `desk_app/styles.css`, `scripts/desk-demo-seed.py`, `scripts/desk-drive.mjs`, tests.
**Why**: the owner sees where a request's work stands without reading a job log, answers the two questions only they can (go on spending, deploy) with one button, and says whether a delivery is what they wanted.
**Side effects**: the fleet strip shows "Requested work $X this week, list-equivalent" once any worker has run. A thumbs-down reopens the delivered request and wakes the manager with the note. Verified in headless Chrome: 43 checks (`scripts/desk-drive.mjs`), screenshots at 1280 px.
**Gotchas discovered**: an approval card must not offer Dismiss: dismissing a spend question leaves the request over its limit with no open card, and the next tick raises the same question again. "No" is "Stop this request" (cancels the request, which cancels its orders). An approved deploy shows under The Server's activity, not the project's: it is the owner's own `deploy-director` job and carries no project scope.

## 2026-12-04 — Phase 2, task 10: deploy orders follow each project's rule; Approve is the owner's

**Agent task**: Project Desk phase 2, plan task 10 (owner decision 2026-12-03: "follow each project's rule").
**Files changed**: `src/desk/actions.py` (`deploy_autonomy`, `approve_deploy`, `item_action` gains `approve`, a deploy order's job runs from the server root), `src/desk/tools.py` (`_deploy_allowed`), `src/desk/orders.py` (`deploy_description`), `src/desk/rules.py` (`DEPLOY_SOURCE_PREFIX`), `skills/pm/SKILL.md` (a passed deploy order means dispatched), tests.
**Why**: without deploy orders "delivered" would mean "pushed". With them, a `gated-auto` project goes live under its own gates, and anything else waits for the owner's click.
**Side effects**: the Desk's `/api/desk/items/{id}/actions` accepts `approve`. An approved deploy is the OWNER's job (`created_by="web"`): it sends the usual completion card and is retried by the runner's own chain, unlike Desk jobs.
**Gotchas discovered**: `delivery.classify_trigger("desk")` is "human", so the runner will not refuse a Desk deploy on a `human-approval` project; `open_work_order` must. `deploy-director` reads its target from the START of its description and must not be given a `project_slug` (it runs from the server root).

## 2026-12-04 — Phase 2, tasks 8 and 9: review wakes, backoff, manager health; the manager orders and reviews

**Agent task**: Project Desk phase 2, plan tasks 8 and 9 (one commit: the `review` mode in `rules.PM_MODES` and the skill section that implements it must land together).
**Files changed**: `src/desk/rules.py` (`PM_MODES` gains `review`; `BACKOFF_S`, `MAX_UNPRODUCTIVE`, `next_wake_after`, `review_triggers`, `review_fingerprint`), `src/desk/tick.py` (`_wake_reviews`, `_score_reviews`, `_manager_health`, `_system_guards`), `src/desk/actions.py` (`enqueue_pm(triggers=)`, the owner-wake cap, Done on a manager-health card resumes the manager), `src/config.py` and `.env.example` (`DESK_OWNER_WAKES_PER_DAY`), `skills/pm/SKILL.md` (*Ordering work*, `## Mode: review`, the three order tools, what to say when orders are switched off), the charter and registry rows, tests.
**Why**: "did I deliver the last request? If not, why not?" — the tick asks every minute for free, and wakes the manager only when the answer changed or went stale; a manager that keeps changing nothing hands the request to the owner instead of looping.
**Side effects**: with `DESK_ORDERS_ENABLED=1`, a request recorded in phase 1 as `planned` (nothing ordered) triggers one review wake ten minutes after this deploys. A manager whose last three jobs failed is paused on the first tick after deploy. `_FAILED_WORDS` has a line for a failed review.
**Gotchas discovered**: a `running` order with no job is failed by the orchestrator on the next tick ("its worker job cannot be found") — a test that parks an order in `running` by hand creates a real failure and a real review wake. The fake store stamps events with wall-clock time while tick tests run a few minutes ahead of it: compare `finished_at` against event times with that in mind.

## 2026-12-04 — Phase 2, task 7: the tick advances work orders

**Agent task**: Project Desk phase 2, plan task 7 (and phase 1's deferred minors 14 and 16, which sit in the same file).
**Files changed**: `src/desk/tick.py` (`_advance_orders`, `_start_worker`, `_start_evaluator`, `_finish_order`, `_spend_hold`, `_close_delivered`; `COLLECT_TIMEOUT_S`; check notes with order progress), `src/desk/rules.py` (`check_note(order_note=)`, `SPEND_SOURCE_PREFIX`, `DELIVERED_CLOSE_DAYS`), `src/desk/orders.py` (`order_note` says why a queued order is held), `src/desk/actions.py` (`approve_spend`; cancelling a request cancels its orders), tests.
**Why**: the orchestrator is the part of "did I deliver the last request?" that costs nothing: it runs every minute, moves each order one step and writes where things stand in words.
**Side effects**: the tick now reads a finished worker's audit log (once, when it hands the order to the evaluator) and asks `quota.is_paused` on every tick that has open orders. The check note of a `planned` request no longer says building "is not switched on" while `DESK_ORDERS_ENABLED=1`. Minor 14: a git collection still running after 15 minutes is cancelled and replaced. Minor 16: a failed briefing is marked seen before its chat line is written.
**Gotchas discovered**: a row-like that the fake store mutates in place and the real store returns fresh must have its `status` and `round` read into locals BEFORE the guarded update — otherwise the "put it back" path uses the new values and the tests still pass against the fake.

## 2026-12-04 — Phase 2, task 6: the order tools and the evaluator's verdict

**Agent task**: Project Desk phase 2, plan task 6.
**Files changed**: `src/desk/tools.py` (`open_work_order`, `cancel_work_order`, `desk_order`, `record_verdict`, `ToolSpec.roles`, `specs_for`, `desk_brief` gains `orders` / `order_kinds` / `triggers` / the day's worker-job count), `src/desk/actions.py` (`cancel_order`), `src/runner/mcp_desk.py` (`tool_names_for`, the server lists a role's tools only), `src/runner/session.py` (allowed tools by role), tests.
**Why**: the manager's only dispatch channel and the evaluator's only write, each checked on the server: a manager cannot be talked into ordering what its desk may not, and a verdict cannot be forged or replayed.
**Side effects**: `desk_brief.orders_enabled` now reflects `DESK_ORDERS_ENABLED` (it was a constant `false`). Orders can be opened but nothing advances them until task 7; deploy orders stay refused until task 10; the `gpt` lane until milestone 2. `tools.call` now carries the whole context forward (`dataclasses.replace`) instead of rebuilding it.
**Gotchas discovered**: the cap of six counts every order of a request except a cancelled one — counting only open ones would let a manager loop by failing and re-opening.

## 2026-12-04 — Phase 2, task 5: the `pm-worker` and `pm-evaluate` skills

**Agent task**: Project Desk phase 2, plan task 5.
**Files changed**: `skills/pm-worker/SKILL.md`, `skills/pm-evaluate/SKILL.md` (new), `.context/SKILLS_REGISTRY.md`, `.context/org/divisions/project-office/CHARTER.md`, `tests/test_desk_skill.py`.
**Why**: `app-patch` stops to wait for the owner's approval in a Telegram thread, which a desk order cannot give; `pm-worker` treats the order's brief as the approved plan. The evaluator is a separate, read-only session on the strongest model (owner, 2026-12-04: "Opus 4.8 builds, Opus 5 checks").
**Side effects**: none until the tick starts order jobs (task 7). `pm-worker` declares no `escalation`: the orchestrator owns retries.
**Gotchas discovered**: the lint's `role_privileges` check compares the charter row's Role and Privilege cells with the frontmatter, so a skill and its charter row must be written together.

## 2026-12-04 — Phase 2, task 4: order jobs — who they are and what they are told

**Agent task**: Project Desk phase 2, plan task 4.
**Files changed**: `src/desk/actions.py` (`enqueue_order_job`, `order_job_payload`), `src/desk/tools.py` (`ToolContext.item_id/order_id/round`), `src/runner/session.py` (`provisions_env_files` by role), tests (`test_desk_actions.py`, `test_desk_tools.py`, `test_desk_tick.py`).
**Why**: a worker and an evaluator are ordinary runner jobs the Desk creates; marking them as Desk jobs keeps the runner's escalation chain, Telegram job cards and learning extraction out of an order's accounting.
**Side effects**: a Desk WORKER's clone now receives the project's `delivery.env_files` (it runs the tests); a manager's and an evaluator's still do not. Nothing creates these jobs until the tick's order step (task 7).
**Gotchas discovered**: `enqueue_order_job` must be called AFTER the order's status was claimed with a guarded update; it records the job on the order itself. With one primary project per desk, an order on the `knowledge` desk always runs in `research` — a desk with several projects cannot yet say which one an order is for.

## 2026-12-04 — Phase 2, task 3: order settings and each desk's order list

**Agent task**: Project Desk phase 2, plan task 3.
**Files changed**: `src/config.py` and `.env.example` (`DESK_ORDERS_ENABLED`, `DESK_ORDERS_PER_REQUEST`, `DESK_WORKER_JOBS_PER_DAY`, `DESK_REQUEST_PAUSE_USD`), `src/desk/config.py` (`DeskSpec.order_kinds`, `.deploy_target`, the `orders:` block), `desk.yml`, `tests/test_desk_config.py`.
**Why**: what a manager may order is tracked configuration the manager cannot edit; the loader refuses a roster that lists a kind `orders.is_forbidden_kind` rejects.
**Side effects**: none at runtime until the order tools exist (task 6). `platform` lists nothing: the server repository is ordered through `server-patch` / `new-skill` in milestone 2.
**Gotchas discovered**: none.

## 2026-12-04 — Phase 2, task 2: migration 010 and the work-order store

**Agent task**: Project Desk phase 2, plan task 2.
**Files changed**: `alembic/versions/010_desk_orders.py` (new), `alembic/applied_history.txt`, `src/models.py` (`DeskWorkOrder.model`, `DeskItem.spend_ok_usd`, indexes), `src/desk/store.py` (order CRUD and queries), `src/desk/rules.py` (`desk_role`, `DESK_ROLES`, `OVERHEAD_ROLES`), `tests/desk_fakes.py`, `tests/test_desk_models.py`, `tests/test_migrations.py`, `tests/test_desk_store_pg.py`, `tests/test_desk_rules.py`.
**Why**: orders need to be found from a job (`order_for_job`), advanced without two ticks doing the same step (`update_order(expect_status=)`), and costed per request (`worker_spend_usd`).
**Side effects**: `desk_overhead_usd` now counts by ROLE (managers and evaluators), not by kind `pm`; a worker's cost belongs to its request. Until evaluators exist the number is the same as before.
**Gotchas discovered**: `pgtest … tests/test_migrations.py` needs `-k "not configured_db"`: `test_configured_db_current_revision_has_a_script` reads the configured database, which under `pgtest` is the throwaway name that does not exist.

## 2026-12-04 — Phase 2, task 1: the pure work-order rules

**Agent task**: Project Desk phase 2 ("Ask → delivered"), plan `docs/superpowers/plans/2026-12-04-project-desk-phase2.md`, task 1. Owner go-ahead for phase 2: 2026-12-04.
**Files changed**: `src/desk/orders.py` (new), `tests/test_desk_orders.py` (new).
**Why**: the order state machine, the validation of what a manager may order and the text a worker and an evaluator are given are decided in one pure module, so the tick and the tools only perform what it says.
**Side effects**: none yet — nothing imports it until tasks 4–7.
**Gotchas discovered**: a session sees its job DESCRIPTION and nothing else of the job, so the brief, the acceptance criteria and the findings all travel in the description. The audit log keeps only the first 500 characters of a command's output and no exit code on the Claude lane, so a worker prints `DESK-TEST exit=<n> cmd=<cmd>` FIRST and the evidence is read from that line.

## 2026-12-03 — A delivery date given without a time is a day, not midnight UTC

**Agent task**: found on the fourth real briefing (The Server): the manager passed `delivered_at: "2026-12-03"` for seven deliveries.
**Files changed**: `src/desk/tools.py` (`_delivered_at`, new `_named_commit_date`, `_DATE_ONLY`), `tests/test_desk_tools.py`.
**Why**: a date-only value was stored as 00:00 UTC, which is the evening before in the owner's time zone, so something shipped on 12-03 read as shipped 12-02.
**Side effects**: a date-only `delivered_at` now becomes the named commit's own timestamp when that commit was made within one day of the stated date, else 12:00 UTC. A value with a time is still taken as written. Rows already stored at exactly 00:00:00 UTC are corrected by hand after this deploys. **Done 2026-12-03 22:46Z, after `8acbfc1` deployed**: 15 rows (platform 7, content-forge 4, pickem 3, knowledge 1) in one transaction, by the same rule as the code — 8 took their commit's time, 7 moved to 12:00 UTC. The before-values are in the `delivery_dates_corrected` row of `desk_events`. None of the 44 deliveries is left at midnight UTC or at its creation time.
**Gotchas discovered**: none new; same family as the entry below — a stored value that is exact for one reader (UTC) and wrong for the one who looks at it.

## 2026-12-03 — A delivery is dated when it shipped, not when it was recorded

**Agent task**: found while checking the first two real briefings (owner's instruction: check each board before starting the next).
**Files changed**: `src/desk/tools.py` (`_delivered_at`; `record_delivery` schema text), `src/desk/store.py` (`commit_date(desk_id, sha)`), `src/desk/rules.py` (`SHA_PREFIX`), `skills/pm/SKILL.md` (intake step 6 and the tool list), tests (`test_desk_tools.py`, `test_desk_skill.py`, `test_desk_store_pg.py`, `desk_fakes.py`).
**Why**: `record_delivery` defaulted `delivered_at` to now. The Props manager passed dates; the Atlas manager did not, and ten deliveries from 2026-11-18 to 2026-12-03 all read "shipped today", which also breaks the board's ordering and ages.
**Side effects**: a `record_delivery` call with no `delivered_at`, no collected commit and no open request as `item_id` is now refused with a sentence saying what to pass. That includes an undated REPLAY of a delivery already recorded (the date is worked out before the dedupe lookup): the manager passes a date and gets `created: false`. The ten Atlas rows already written keep today's date until they are corrected by hand after this deploys; re-recording cannot repair them, because `add_delivery` returns the existing row for a known `dedupe_key`. **Done 2026-12-03 21:47Z, after `cbea9e9` deployed**: one transaction set eight rows from `desk_commits` (the commit named by each `dedupe_key`) and two from the dated CHANGELOG entries their own `why_source` names (`alpha-govern…` → 2026-12-01, `trader-T-005…` → 2026-11-22, both 12:00Z); before, all ten read 2026-12-03 20:54Z/20:55Z. A `delivery_dates_corrected` row in `desk_events` records it. No delivery on any desk is left stamped at its creation time.
**Review (independent, 2026-12-03: "LGTM with fixes")**: the first version let ANY `item_id` take "now" (a loop result linked to its workstream card reproduced the defect) → only an open request does; this entry claimed the hand correction as done → reworded. Also from that review: the date is the newest of all the commits a delivery names, up to `1 + MAX_LIST` of them (was 12); the skill says "never today unless it shipped today" and standup step 4 names `delivered_at`; tests pin the future-date clamp and a commit date beating `item_id`. Deferred minor: an undated replay is refused rather than answered `created: false`.
**Gotchas discovered**: a tool default that is right for one caller (a request delivered now) was silently wrong for another (history read at intake). When a field's honest value cannot be derived, refuse rather than default.

## 2026-12-03 — Urgent "Needs you" cards send one Telegram message

**Agent task**: spec §5.9 ("High-severity actions also send one Telegram message through the existing outbox"), pulled forward from phase 3 on the owner's decision of 2026-12-03 (asked: "how should you find out?" — answered: "Telegram, urgent only, now").
**Files changed**:
- `src/desk/rules.py` — `needs_alert(item, now)` (open owner action, severity `high`, not snoozed), `alert_text(cards, base_url=)` (one message: a single card shows title, why, effort and where to look; several cards are a short list, six lines then "and N more"), `ALERT_EVENT`.
- `src/desk/store.py` — `alerted_item_ids(item_ids)`.
- `src/desk/tick.py` — step `alerts` (`_alert_needs_you`), `ALERT_GAP_S = 600`, `TickState.last_alert`.
- `src/config.py`, `.env.example` — `DESK_ALERTS_ENABLED` (default on), `DESK_PUBLIC_URL` (default empty).
- `src/notify/` — ops kind `desk_needs_you` (see that module's changelog).
- Tests: `tests/test_desk_rules.py`, `tests/test_desk_tick.py`, `tests/test_desk_config.py`, `tests/test_notify_telegram.py`, `tests/test_desk_store_pg.py`, `tests/desk_fakes.py`.
**Why**: as built, nothing told the owner that a card was waiting; they had to open the Desk.
**Side effects**: the launch card "Put Cloudflare Access in front of the dashboard hostname" is `high`, so the first tick after this deploys sends one message for it. A card is told about once, ever (the mark is a `needs_you_alert` row in `desk_events`); snoozing delays an untold card, it does not re-announce a told one. No message when `DESK_ENABLED=0`.
**Gotchas discovered**: see `skills/GOTCHAS.md` — manager-written text in a Telegram message must not be tappable.
**Review (independent, 2026-12-03: "LGTM with fixes")**: the first sanitiser broke a sigil only when a word character followed it; Telegram deletes eight code points before parsing, so `/<U+202E>resume` arrived tappable. Fixed test-first: format characters dropped, zero-width space after every `/ @ # $ .`. Also from that review: the alert mark carries `notice_id`; tests for a newline forging a line, a card on a desk no longer in `desk.yml`, and `$`. Deferred minors: a notice the outbox gives up on is not re-sent; marks are written one transaction per card after the enqueue; link previews are on; `alerted_item_ids` SQL runs only in the opt-in Postgres test; message order is not asserted.

## 2026-12-02 — Review fix pass (independent whole-branch review: "LGTM with fixes")

**Agent task**: Project Desk phase 1, Task 13 — the final review's Critical and Important findings, fixed test-first in one pass.
**Files changed** (finding → fix):
- **C1, a `desk` payload could be forged through the dispatch tool** → `rules.is_desk_job(payload, created_by)` requires `created_by == "desk"`; used by `tools.context_from_job`, `tools.job_desk`, `store.pm_jobs_in_flight` / `latest_pm_jobs` / `desk_overhead_usd`, the tick and the three `main.py` hooks. `runner/mcp_dispatch.py` refuses `kind="pm"` and strips `desk` from payloads.
- **I1, `upsert_item` bypassed the card rules** → an upsert that lands on an open card goes through `tools._update_existing`: kind cannot change, the owner's words and `source` are kept, closing an owner action needs evidence, a rename returns `replaced_title`. `update_item` refuses a `body` change on an owner-sourced card. New `store.open_item_by_source`.
- **I2, a failed briefing was invisible and likely** → `skills/pm` `max_turns` 150, intake writes as it goes; the tick posts "`<name>`'s briefing did not finish: …" in the chat when an intake or standup job fails.
- **I3, a `pm` row left `queued` when the Redis push failed** → `actions.enqueue_pm` cancels the row and raises `WakeFailed`; an owner message is still saved and re-woken by the tick.
- **I4, the collector could stall the tick** → collection is a background task (`TickState.collect_task`); steps are isolated (`errors` in the summary); `collector_problem` events of the last 24 h are shown on the project screen (`store.list_events`, `views._collector_problems`).
- **I5, the check note's age reset on every touch** → `rules.check_note` ages from `created_at` ("asked 9 d ago, planned…").
- **I6, a job queued for days was never seen** → `store.latest_pm_jobs` filters on `completed_at`.
- Re-graded up from minor: every Desk POST requires JSON (cross-site guard, 415); an over-long step is refused instead of cut; an owner action needs `unblocks` and `effort` too (spec §5.9); the kill switch also stops PM tools; the skill says what it reads is data, not instructions, and answers `unanswered` in every mode; a card-click note cannot become a request; the production checkout is read, never fetched; the fleet strip says "list-equivalent" in view.
- Tests: `tests/test_desk_*.py` (+~40), `tests/test_mcp_tools.py`; the API fixtures no longer depend on `WEB_AUTH_TOKEN` being empty or on Desk settings being at their defaults (the deploy gate runs with production's `.env`).

**Why**: see the finding list. C1 mattered most: without it any dispatch-capable session that had read hostile text could post in the owner's chat as a manager.

**Side effects**: `rules.is_desk_job` takes two arguments. A `pm` job enqueued by anything but `desk/actions.py` runs with no desk tools and is escalated like any other job. Deferred minors are listed in the phase 1 plan's "As built" section.

## 2026-12-02 — Module docs, system map, troubleshooting

**Agent task**: Project Desk phase 1, Task 12.
**Files changed**:
- `.context/modules/desk/CONTEXT.md` (complete), `skills/PATTERNS.md` (demo data + browser run; adding a tool; adding a store function), `skills/DEBUG.md` (first checks).
- `.context/SYSTEM.md` — module-graph rows for every `src/desk/*.py`, `src/runner/mcp_desk.py`, `src/gateway/desk_api.py` and the demo scripts; a "Project Desk" section.
- `.context/modules/runner/CONTEXT.md`, `.context/modules/gateway/CONTEXT.md`, `.context/modules/hosting/{CONTEXT,CHANGELOG}.md`, `SERVER.md`, `docs/TROUBLESHOOTING.md` (three symptoms), `.context/INDEX.md`, `.env.example`.
- `Caddyfile` — the apex forwards only `/api/projects/public` (see the hosting changelog).

**Why**: CLAUDE.md's documentation map; and spec §5.11's proxy narrowing, done as a tracked change with the reload left as an owner card.

**Side effects**: the Caddyfile change is inert until Caddy is reloaded on the server.

## 2026-12-02 — The Desk app

**Agent task**: Project Desk phase 1, Task 11.
**Files changed**:
- `desk_app/` — NEW, build-less ES modules served at `/desk`: `index.html`, `styles.css`, `icon.svg`, `app.js` (hash router, one polling loop for the screen in view, the fleet strip), `api.js`, `ui.js`, `views/home.js`, `views/project.js`, `views/item.js`, `views/job.js`, `views/cards.js`.
- `scripts/desk-demo-seed.py`, `scripts/desk-demo-server.py`, `scripts/desk-drive.mjs` — a throwaway demo database, a hermetic gateway on it (in-memory Redis) and a headless-Chrome run of 28 checks. All three refuse any database whose name does not start with `aiserver_desk_demo_`.
- `desk.yml`, `skills/pm/SKILL.md`, `src/desk/tools.py` — steps put anything to copy between backticks; the app gives exactly that text a Copy button.
- `tests/test_desk_app_static.py`.

**Why**: the owner manages projects from this page instead of terminals and markdown files.

**Side effects**: none outside the app. Rules the static test enforces: no `innerHTML` (or any other HTML sink), no inline script, no URL to another origin, every file a type the server serves, requests only to `/api/desk/*` and `/api/jobs/*`, the words "spent"/"billed" never appear. Found by the browser run and fixed: a card stayed on screen after its answer was sent while the answer box still had focus (`cards.js` now blurs before refreshing).

## 2026-12-02 — Views

**Agent task**: Project Desk phase 1, Task 10.
**Files changed**:
- `src/desk/views.py` — pure shaping: `card`, `delivery_card`, `message_out`, `manager_out`, `commit_out`, `job_out`, `build_fleet`, `build_home`, `build_project`, `build_item`.
- `tests/test_desk_views.py`.

**Why**: the API routes stay a list of store calls; everything about what the app sees is one pure module.

**Side effects**: money appears only as `cost_usd_list` / `week_usd` (list-equivalent). Ages under 48 hours are shown in hours ("24 h"), then days.

## 2026-12-02 — The tick

**Agent task**: Project Desk phase 1, Task 9.
**Files changed**:
- `src/desk/tick.py` — `desk_loop(shutdown)` and `tick_once(now, state)`: first-run hiring and seeding; the collector every 10 minutes; manager bookkeeping from finished `pm` jobs (`pm_job_seen` events make it once per job); a check note in words on every open request (rewritten when the words change or every 10 minutes); re-wake of a manager whose owner message is 3 minutes unanswered with no `pm` job in flight (3 tries, then a system message in the chat); one standup wake per desk per 20 hours when something happened, behind `rules.may_system_wake`.
- `tests/test_desk_tick.py`.

**Why**: the "timer" the owner asked for must cost nothing when nothing changed. Everything here is SQL and git; the only spend is a wake, and a wake is one ordinary queued job.

**Side effects**: the standup wake is pulled forward from the spec's Phase 2 (boards would go stale the day after intake otherwise). `orders_enabled` is hard-coded false until Phase 2, so a planned request's note reads "building from the Desk is not switched on yet".

## 2026-12-02 — The `pm` skill and the Project Office charter

**Agent task**: Project Desk phase 1, Task 8.
**Files changed**:
- `skills/pm/SKILL.md` — NEW. One skill for every desk: `desk=<id> mode=<intake|respond|standup>`. Opus 5 / high, `acceptEdits`, `isolation: workspace`, `privilege_class: read-only`, tag `needs-desk-mcp`, no dispatch, no subagents, no escalation.
- `.context/org/divisions/project-office/CHARTER.md` — NEW division claiming `pm`.
- `.context/SKILLS_REGISTRY.md` — row for `pm`.
- `src/desk/tools.py` — `desk_brief` now lists each repo with the path the collector would read (`pick_repo_path`), so a PM whose desk covers several projects knows where they are.
- `tests/test_desk_skill.py`, `tests/test_desk_tools.py`.

**Why**: identity (name, voice, desk) comes from the ledger through `desk_brief`, so eight managers are one skill and a successor is a row, not a file.

**Side effects**: `.context/org/ORG.md` does not list the new division — that file is owner-only; the two-line change is a seeded "Needs you" card on the `platform` desk (spec §7 S3).

## 2026-12-02 — The PM's tools

**Agent task**: Project Desk phase 1, Task 7.
**Files changed**:
- `src/desk/tools.py` — `TOOL_SPECS` (nine tools), `call(name, job, args)` (the one entry point: always returns an MCP result, never raises, audits `desk_tool`), `render` (≤ 24,000 characters; a cut list reports `<key>_omitted`), `job_desk`, `context_from_job`.
- `tests/test_desk_tools.py`.

**Why**: the scope of every tool is the desk in the job payload; ids from another desk, unknown statuses, a request without the owner's message, an owner action without why/steps/source, a delivery without a source for its why — each is refused with a sentence the model can act on.

**Side effects**: a `request` can only be created from an owner message (`from_message`), which copies the owner's words into `body` and makes `message:<id>` its `source_ref`. A PM cannot set `answer`, `snoozed_until`, `check_note` or `source`. Closing an owner action requires `evidence` (kept in the `update_item` event). `proposal` cards are refused until Phase 3.

## 2026-12-02 — Owner and system actions

**Agent task**: Project Desk phase 1, Task 6.
**Files changed**:
- `src/desk/actions.py` — `enqueue_pm` (one queued `pm` job per desk; `front=True` LPUSHes for owner messages; standups on Sonnet; a manager's `model` override wins), `post_owner_message`, `item_action` (answer / done / snooze / dismiss / nudge / cancel / reopen with a per-kind matrix), `request_intake`, `ensure_managers`, `ensure_seed_cards`. `ActionRefused` / `NotFound` carry the sentence the owner sees.
- `src/db.py` — comment only: the Desk is a third front-of-queue producer.
- `tests/desk_fakes.py`, `tests/test_desk_fakes.py` — an in-memory `FakeStore` and a parity test that keeps its coroutine signatures equal to the real store's.
- `tests/test_desk_actions.py`.

**Why**: the web process and the tick need the same definition of "wake a PM" and "act on a card".

**Side effects**: PM jobs are created with `created_by="desk"` (origin `system`), so a completed PM job sends no Telegram card. Answering, finishing or nudging a card writes an owner-authored line into the desk chat and wakes the PM; a seed card the owner closed is never recreated; a fired manager is never auto-replaced.

## 2026-12-02 — The commit collector

**Agent task**: Project Desk phase 1, Task 5.
**Files changed**:
- `src/desk/collector.py` — `collect_once(desks)` reads each desk repo's `git log` (last 45 days, 200 commits, the remote default branch plus HEAD) into `desk_commits`, linking commits to jobs and work orders by `Job:` / `Desk-Order:` trailers. `read_repo` never raises: a missing path, a non-git directory, a timeout (20 s) or a failed fetch comes back as one sentence and is written as a `collector_problem` event at most once a day per repo.
- `tests/test_desk_collector.py` — parsing (bad bytes, long fields), a real temporary repo, timeout, failed fetch, one unreadable repo beside a readable one.

**Why**: the owner's terminal work never reaches the job queue; git history is the one record every project keeps.

**Side effects**: `git fetch` updates remote-tracking refs in the runtime clones (refs only; working trees untouched). Git runs in a worker thread.

## 2026-12-02 — The ledger store

**Agent task**: Project Desk phase 1, Task 4.
**Files changed**:
- `src/desk/store.py` — every statement against `desk_*` (managers, items, messages, deliveries, commits, events) and the read-only `jobs` queries the Desk needs (`recent_jobs`, `pm_jobs_in_flight`, `latest_pm_jobs`, `desk_overhead_usd`), plus `counts_by_desk`. A missing table (SQLSTATE 42P01) is raised as `LedgerUnavailable`.
- `tests/desk_pg.py` — opt-in fixture: derives an `aiserver_desk_test_*` database, runs the real alembic chain into it, drops it; refuses any other name.
- `tests/test_desk_store_pg.py` — 2 always-on tests, 14 round-trips that run with `AI_SERVER_RUN_DB_TESTS=1`.

**Why**: one module owns the SQL so the rules stay pure and the web process and the runner share one definition of every write.

**Side effects**: none on existing code. Gotcha recorded in `skills/GOTCHAS.md`: run the opt-in tests with a `POSTGRES_DSN` whose database name does not exist (the fixtures replace the name), so nothing unpatched can reach a real database.

## 2026-12-02 — Pure ledger rules

**Agent task**: Project Desk phase 1, Task 3.
**Files changed**:
- `src/desk/rules.py` — vocabularies (`ITEM_KINDS`, `ITEM_STATUSES`, `TERMINAL_STATUSES`, `BLOCKED_ON`, `SEVERITIES`, `PM_MODES`, `DESK_KINDS`), `validate_item` / `validate_status` / `validate_delivery` (sentences, not codes), `check_note` (the tick's answer in words), `needs_you_key`, `board_column`, `is_snoozed`, `parse_trailers`, `humanize_age`, `clip`, `may_system_wake`, `week_overhead_ok`, `is_desk_job`, `default_status`.
- `tests/test_desk_rules.py`.

**Why**: what a card may say and when the tick may wake a model are decisions; keeping them pure makes every one of them testable without a database.

**Side effects**: none.

## 2026-12-02 — desk.yml roster and its loader

**Agent task**: Project Desk phase 1, Task 2 (plan-2026-12-02-project-desk-phase1).
**Files changed**:
- `desk.yml` — eight desks (atlas, sportsbetting, moneymachine, pickem, baseball-bingo, content-forge, knowledge, platform): projects, repos, skill prefixes, primary documents, PM name and voice, a bench of two, and three launch cards on `platform`.
- `src/desk/config.py` — `load_desks` / `get_desk` / `desk_for_job`, frozen dataclasses, validation that names the desk and field.
- `src/config.py` — `desk_enabled`, `desk_weekly_budget_usd` (40), `desk_system_wakes_per_day` (6).
- `tests/test_desk_config.py`.

**Why**: a desk id is not a project slug (`knowledge` covers three projects, `platform` none), so the mapping has to live somewhere tracked; mutable state stays in Postgres because production is pull-only.

**Side effects**: none yet — nothing imports the loader until the store and tick land.
