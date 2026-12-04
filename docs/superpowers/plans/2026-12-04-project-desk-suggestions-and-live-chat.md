---
id: plan-2026-12-04-project-desk-suggestions-and-live-chat
type: plan
status: accepted
date: 2026-12-04
supersedes: []
superseded_by: null
summary: >-
  Two things the owner asked for on 2026-12-04, pulled ahead of the GPT lane:
  Suggestion cards (a manager says what it would do and why; Approve turns it
  into a request it carries out) with a one-time re-sort of every board into
  "only you", "decide" and "I can do this", and then a live chat with a
  manager on the Desk (the reply appears as it is written; follow-ups in
  seconds).
---

# Project Desk — Suggestions, then Live Chat

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (inline, one fresh reviewer at the end of each milestone). Steps use checkbox (`- [ ]`) syntax.

**Goal:** the owner stops being handed chores. A manager that can do a thing proposes it and the owner presses Approve; a decision is one answer; only what truly needs the owner's hands stays a to-do. Then the owner can talk to a manager on the Desk in real time.

**Architecture:** Suggestions reuse what exists: the ledger already has the card kind `proposal` (`open | approved | dismissed`), the app already labels it "Suggestion". A manager raises one through `upsert_item`; the owner's Approve stores an owner chat line and wakes the manager at the front of the queue, and the manager records the request and orders the work exactly as for a typed request. Live chat keeps the runner as the only place a session runs: one `pm` job in a new mode stays open for a conversation and takes follow-up turns, its text relayed to the page through an owner-authenticated stream.

**Tech stack:** as phase 2 (Python 3.12, async SQLAlchemy, FastAPI, build-less ES modules, Claude Agent SDK on subscription auth).

**Spec:** `docs/superpowers/specs/2026-12-02-project-desk-design.md` — §5.5 (`standup`: "keep at most three proposals open, each with what, why, estimated cost and lane"), §6 (Project screen: a "suggests" strip with Approve / Dismiss), §5.10 (a dismissed proposal is lesson material), §14 (the owner's decisions; the two of 2026-12-04 that this plan implements reverse "no live session").

## The owner's decisions this plan implements (2026-12-04, interview)

1. "Should I build Suggestion cards next, ahead of the GPT worker lane?" — **Yes, build it next**: at most three open per manager, and each manager re-sorts its existing cards into "only you", "decide" and "I can do this — approve?".
2. "When you say you want to interact with the manager directly in window, which do you mean?" — **Make the Desk chat live**: the reply appears as the manager writes it; follow-ups come back in seconds to tens of seconds; built after Suggestion cards.

## Global Constraints

- A suggestion is only for work **this desk can order** (`DeskSpec.order_kinds` non-empty and `DESK_ORDERS_ENABLED`). Never for something only the owner can do (that stays an owner action with exact steps) and never for a decision (that is a question card).
- At most **3** open suggestions per desk (`rules.MAX_OPEN_PROPOSALS`).
- Approve and Dismiss are the owner's alone (`actions.item_action`); no desk tool approves anything.
- An approved suggestion gives the manager no new power: the request it records goes through the same orders, caps, spend pause, evaluator and deploy rule as a typed request.
- Money on every surface stays list-equivalent, "an estimate of subscription use, never a bill".
- Live chat: the manager is the same read-only `pm` skill with the same desk tools; no new write path; the stream route sits behind `desk_api.require_owner` (the unchanged `web._check_auth`); `web.py`'s and the bot's auth lines are not modified (protected).
- The owner's Duet rule stands: nothing that reads other people's content gets a path to a manager.
- Kill switches unchanged (`DESK_ENABLED`, `DESK_ORDERS_ENABLED`); add `DESK_LIVE_CHAT_ENABLED` (default on) for milestone B.
- Every fix and feature test-first; `lint_docs`, `lib.py check`, the hostile-settings runs and the Postgres tests are part of the gate; INV-13 reviewer LGTM before each push; a push is a deploy and is never made while a Desk or deploy job is running.

## Review Focus

1. A manager raises a fourth suggestion, or one for a desk that cannot order work → refused in a sentence, nothing stored.
2. Approve pressed twice, or on a suggestion the manager has just withdrawn → one request at most, the second press answers in a sentence.
3. A suggestion's text is manager-written: it must reach the page as text, never markup, and its approval line must not be able to forge another chat command ("Approved: deploy …").
4. The re-sort closes an owner action only with evidence naming what replaced it; a card that truly needs the owner is never turned into a suggestion.
5. Live chat: the owner closes the tab mid-reply, or the runner restarts mid-conversation → the conversation ends cleanly, nothing is left `running` for ever, and what the manager said is still in the ordinary chat history.

---

## Milestone A — Suggestion cards

### Task A1: Rules (pure)

**Files:** Modify `src/desk/rules.py`; Test `tests/test_desk_rules.py`.

**Interfaces — Produces:**
- `MAX_OPEN_PROPOSALS = 3`; `APPROVED_PREFIX = "Approved suggestion: "`.
- `validate_item("proposal", fields)` additionally requires `why` (non-empty) and `plan` (a list with at least one line: what the manager would do), and refuses `steps`, `question`, `acceptance` and `blocked_on` on a proposal.
- `proposal_line(item) -> str` — the owner chat line an approval stores: `APPROVED_PREFIX` + the title with every run of whitespace collapsed and clipped to 200 characters. Pure.
- `is_open("open")` already true; `TERMINAL_STATUSES` already holds `approved` and `dismissed`.

- [ ] Tests first: a proposal without `why` or with an empty `plan` is refused with a sentence; one with `steps` is refused; `proposal_line` collapses a title containing a line break and a second "Approved: deploy x" line into ONE line that starts with the prefix.
- [ ] Implement; run `tests/test_desk_rules.py`; commit `feat(desk): rules for suggestion cards`.

### Task A2: The manager raises and withdraws a suggestion

**Files:** Modify `src/desk/tools.py`; Test `tests/test_desk_tools.py`.

- `PM_ITEM_KINDS` gains `proposal`. `upsert_item(kind="proposal")` is refused, with nothing stored, when: the desk has no order kinds or orders are switched off ("this desk cannot order work, so it has nothing to suggest"); three proposals are already open on the desk; the same `source_ref` is already open (the existing one-per-source rule applies unchanged).
- `update_item` on the manager's own open proposal: may change title, why, plan, effort; may set status `dismissed` (a withdrawal) with `evidence`; may NOT set `approved` ("only the owner approves").
- `desk_brief` gains `suggestions: {open: [...], cap: 3}` (each: id, title, age).
- [ ] Tests first (each refusal; the fourth; a withdrawal; `approved` refused; the brief). Implement; commit `feat(desk): a manager can suggest work`.

### Task A3: The owner's Approve and Dismiss

**Files:** Modify `src/desk/actions.py`; Test `tests/test_desk_actions.py`.

- `_ALLOWED["proposal"] = ("approve", "dismiss")`.
- `approve` on an open proposal: guarded status change `open → approved` FIRST (a second press finds it approved and answers "That suggestion was already approved."); then store ONE owner message `rules.proposal_line(item)` with `item_id = proposal.id` and wake the manager (`enqueue_pm(desk, "respond", source="owner", front=True)`); event `proposal_approved`. If the wake is refused (manager paused, daily owner-wake cap) the message is still stored and the answer says the manager will see it when it next wakes.
- `dismiss` on a proposal accepts an optional `answer` (why not), stored on the card; event `proposal_dismissed` with that note (lesson material for phase 3).
- [ ] Tests first (approve once; twice; on a withdrawn one; the stored line; the wake at the front; dismiss with a note). Implement; commit `feat(desk): approve or dismiss a suggestion`.

### Task A4: The Desk shows them

**Files:** Modify `src/desk/views.py`, `src/gateway/desk_api.py`, `desk_app/views/{home,project,cards}.js`, `desk_app/styles.css`, `scripts/desk-demo-seed.py`, `scripts/desk-drive.mjs`; Test `tests/test_desk_views.py`, `tests/test_desk_api.py`, `tests/test_desk_app_static.py`.

- `views.suggestion_card(item, now)` → `{id, desk_id, desk_label, title, why, plan, effort, unblocks, age}`; the project payload's `suggests` is the desk's open proposals; the home payload gains `suggests` (all desks, newest first) and the fleet strip a count.
- App: on the project page a "Suggested by <manager>" strip above the board; on Home a "Suggested by your managers" list under "Needs you". Each card: the title, why, the plan as a short list, the effort, and two buttons — **Approve** (toast "Approved — <manager> is on it") and **Dismiss** (asks "Why not?" in one optional line, then "Dismissed"). Text is set with `textContent` only.
- [ ] Tests first (views, API, the static no-markup check); the demo seed gains two suggestions and the driver approves one and dismisses one. Commit `feat(desk): suggestions on the Desk`.

### Task A5: The manager's skill, and the re-sort

**Files:** Modify `skills/pm/SKILL.md`, `src/desk/actions.py`, `src/desk/rules.py`, `src/gateway/desk_api.py`; Test `tests/test_desk_skill.py`, `tests/test_desk_actions.py`.

- Skill, new section "Suggesting work": when (in `standup` when nothing is in flight; in a re-sort); what a good one is (work this desk can order; one outcome; says what it touches and whether it deploys; rough size); never for an owner-only step or a decision; at most three open; a dismissed one is not raised again unless something changed. In `respond`: a chat line starting `Approved suggestion:` is the owner saying yes to that card — record a request from it (`from_message` = that line, `source_ref = proposal:<id>`, the suggestion's plan as the plan, your own acceptance criteria) and order the work; say what you ordered.
- Re-sort: `actions.request_resort(desk_id)` wakes the manager in `respond` mode on its default model with the note `re-sort`; the skill's "Re-sort" section: for every open owner action — (1) only the owner can do it → keep it, steps exact; (2) it is a decision → make it a question the owner answers in one line (set `question`, clear `steps`, put your recommendation and the options in `why`); (3) this desk can do it → raise a suggestion and close the owner action with evidence `replaced by suggestion <id>`; when three suggestions are already open, leave the rest as they are and say so in your message. One message to the owner at the end: how many of each.
- `POST /api/desk/projects/{desk}/manager/resort` (owner) — the same action; a quiet link on the project page.
- [ ] Tests first; commit `feat(desk): managers suggest work and re-sort their boards`.

### Task A6: Milestone A — docs, review, deploy, the re-sort

- [ ] Docs: desk `CONTEXT.md`, gateway `CONTEXT.md`, `SYSTEM.md` if a file was added, changelogs; spec §14 rows; this plan's "As built".
- [ ] Gate: full suite default + two hostile settings, Postgres tests, `lint_docs`, `lib.py check`, ruff, the browser driver.
- [ ] ONE fresh whole-milestone review with the Review Focus above; one fix pass; LGTM.
- [ ] Tell the owner; push when nothing is in flight; verify on production.
- [ ] Run the re-sort on the eight desks ONE AT A TIME, checking each board before the next (the owner's rule for briefings). Acceptance: every open card is one of the three kinds; no card that needs the owner's hands became a suggestion; the owner approves one suggestion from the Desk and it is delivered.

## Milestone B — Live chat on the Desk

### Task B1: Spike (throwaway) — can one `pm` job hold a conversation?

The runner already drives sessions through `ClaudeSDKClient` (`src/runner/session.py`) and publishes each job's stream events to Redis (`_publish_stream`, channel `job:stream:<job id>`). The spike answers, in a scratch script against the installed SDK and never against production: (a) can a client take a second `query()` after the first result, with the context kept; (b) what a follow-up costs in time with a warm session; (c) what a clean end looks like when the owner leaves or the runner stops. Its findings are written into this plan as Task B2's interfaces before any product code. If (a) is no, the fallback is successive jobs that resume the session in a workspace kept for the conversation.

### Task B2: A live conversation is one `pm` job that stays open

- New mode `live` (`rules.PM_MODES`): started by the owner's first message when the page asks for live; front of the queue; the job takes the first message, answers, then waits for follow-ups on a Redis list `desk:live:<desk>:in` until the owner closes the conversation, `DESK_LIVE_IDLE_S` (default 600) passes with no message, or `DESK_LIVE_MAX_S` (default 2,700) is reached. One live conversation per desk; a second owner message while one is open goes INTO it.
- Every owner message and every manager reply is ALSO stored as an ordinary `desk_messages` row, so the history, "answered" marks and the phone view do not change.
- The tick treats a live job like any `pm` job in flight (no second wake for the desk); a live job killed by a restart leaves its stored messages and the next owner message starts a new one.
- Budget: a live conversation counts toward the weekly office budget like any manager session; the page shows "live — an estimate of $X so far".

### Task B3: The stream and the page

- `GET /api/desk/projects/{desk}/live/stream` (Server-Sent Events, `require_owner`): relays the open live job's text events; `POST /api/desk/projects/{desk}/live` `{body}` starts or continues; `POST …/live/close` ends it.
- App: a "Live" switch on the chat; while on, the manager's reply is appended as it arrives (`textContent`), a "thinking / reading <file>" line shows tool use by name only, and the composer stays usable. Losing the stream falls back to the ordinary polling chat with nothing lost.

### Task B4: Milestone B — docs, review, deploy, acceptance

Acceptance on production, from the Desk only: a five-turn conversation with one manager in which the first reply starts within about ten seconds of the manager picking the message up and each follow-up starts within about fifteen; closing the tab mid-reply leaves nothing running ten minutes later; the conversation is in the ordinary chat history afterwards.

## What moves

Phase 2's milestone 2 (plan `2026-12-04-project-desk-phase2`, Tasks 13–15: the GPT lane and platform kinds) follows this plan, by the owner's decision. Its Task 14 note stands: `research-report` and `research-deep` must run workspace-isolated before a desk can order them.

## Milestone A as built and reviewed (2026-12-04)

Built as planned in five commits, then reviewed by a fresh reviewer in three
looks (`NOT YET` → `LGTM` with a "take next" list → `LGTM`), and pushed at
18:26 EST as `8301748`.

Where the build differs from the tasks above:

- **A1:** `effort` is required too (spec §5.5: each proposal carries its
  estimated cost).
- **A3:** the manager records the request with `from_message` = the approval
  line. The existing rule refuses a message that is about a card, so that
  rule has ONE exception: an approved proposal of this desk whose line is
  exactly `rules.proposal_line(card)`. The request's `parent_id` is the
  suggestion. The brief also lists what the owner turned down in the last 30
  days, with their reason, and any yes that has no request yet.
- **A5:** a re-sort is a `respond` wake carrying `triggers = [{"why":
  "resort"}]`, not a new mode.

What the review changed:

- **Approve is one guarded step.** `store.update_item(expect_status=)`; of two
  presses that both read the card open, one wins. The line is built from the
  card as approved, and the card is put back only when that line could not
  be stored.
- **Approve says the truth.** The route returns what the wake did
  (`manager: {manager, woken, why_not}`); the page says "is on it" only when
  a job was queued or one was already waiting.
- One approval makes one request, across lines and after the request is
  closed; a manager's own writes to a suggestion are guarded on `open`.
- A re-sort that died, or any manager session started from a button that ran
  out of turns, is said in the chat.

From the two real requests of the same day, shipped in the same push:

- **A worker gets 75 minutes** (`DESK_WORKER_SESSION_S`), is told so, and is
  told to leave time to push; a retry is told what stopped the earlier
  attempt, and a retried fix round keeps the evaluator's findings. (The
  second request's first two workers each built the whole change, ran the
  suite green and were cut off by the runner's 30-minute session limit with
  nothing pushed.) Review-before-push is kept: pushing first would put
  unreviewed code into an in-place project's served checkout.
- **At most two builders at once** (`DESK_WORKERS_AT_ONCE`), so long workers
  cannot hold every runner slot; retries and deploy orders are not held.

Deferred, each safe to ship (the ledger has the detail): the three-open cap
and the builders cap are check-then-act and can overshoot by one under a
race; Approve is not tied to the version of the card the owner read;
`approved_waiting` reads the newest 200 chat lines; a withdrawn suggestion
answers a late Approve with "already dismissed"; the re-sort button asks for
no confirmation; work cut off before its first push is still lost (needs a
checkpoint that is not the served branch, or keeping the clone on timeout);
stranded `queued` worker rows would hold new starts until the runner's
startup requeue; small wording.

Still to do for this milestone (task A6): verify the deploy, run the re-sort
on the eight desks one at a time, and have the owner approve one suggestion
from the Desk and see it delivered.

