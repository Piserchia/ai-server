"""
Work orders: the pure rules (spec §5.6).

A work order is one independently checkable piece of a request: a worker job
builds it, an evaluator job judges it against its acceptance criteria, and a
failed first round gets one automatic fix round. Nothing here touches the
database, the queue or the clock; `tick.py` reads the rows, asks `next_step`
what to do and does it, and `tools.py` asks `validate_order` before it writes.

Vocabulary
- lane: who builds — `claude` (default), `gpt` (the Codex provider), `grok`.
- round: 1 is the first attempt, 2 the automatic fix round. An order has one
  worker job per round (two if the first was killed from outside) and one
  evaluator job per round (two if the first ended without a verdict).
- `order.job_ids`: the history, a list of
  `{"job": "<uuid>", "role": "worker"|"evaluator", "round": <int>}`.
- `order.evidence["verdict_round"]`: the round `order.verdict` belongs to.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Collection, Sequence

from src.desk import rules

ORDER_STATUSES: tuple[str, ...] = ("queued", "running", "evaluating", "passed", "failed",
                                   "cancelled")
ORDER_OPEN: tuple[str, ...] = ("queued", "running", "evaluating")
LANES: tuple[str, ...] = ("claude", "gpt", "grok")
EVAL_FOCUS: tuple[str, ...] = ("code", "model quality", "data", "docs", "ops", "ux")
VERDICTS: tuple[str, ...] = ("pass", "fail")
ROLES: tuple[str, ...] = ("worker", "evaluator")

MAX_ROUNDS_HARD = 4          # spec §5.6: no order runs more rounds than this
AUTO_FIX_ROUNDS = 1          # only round 1's failure is fixed without the manager
ATTEMPTS_PER_ROUND = 2       # a job killed from outside, or a silent evaluator, runs once more
DEFAULT_EVALUATOR = "pm-evaluate"
DEFAULT_KIND = "pm-worker"
MIN_BRIEF = 80

# Kinds whose result is not a diff to judge: the job finishing is the result.
NO_EVALUATOR_KINDS: frozenset[str] = frozenset({"deploy-director"})

# Never orderable, whatever a desk's list says (spec §5.6, INV-22). The desk's
# own list in desk.yml is the first control; this is the one nobody can edit
# their way around from a board.
_FORBIDDEN_NAMES = frozenset({"god", "pm", "pm-evaluate", "server-deploy", "project-redeploy"})
_FORBIDDEN_SEGMENTS = frozenset({
    "trade", "trader", "execute", "executor",        # anything on an order path
    "govern", "governor", "evaluate", "evaluator",   # a loop's judge
    "manager", "ceo", "god",                         # oversight
})

# Why a job died that says nothing about the work: the runner restarted (every
# deploy does that), the API failed, the window closed.
TRANSIENT_REASONS: frozenset[str] = frozenset({"api_error", "timeout", "interrupted",
                                               "rate_limited"})
_LIVE_JOB = ("queued", "deferred", "running", "awaiting_user")

# Every test of a work order is run through this script (path relative to the
# server root), which prints `DESK-TEST exit=<code> cmd=<what it ran>` first.
# A script, not a shell idiom: the workspace guard treats any `>` — `2>&1`
# included — as a write, and refuses a command that has one and also names a
# path under the production checkout (an in-place project's virtualenv).
TEST_WRAPPER = "scripts/desk-test.sh"


def is_deploy_executor(kind: Any) -> bool:
    """Is a job of this kind an actual deploy — what a deploy director
    dispatches when its preflight is green? A director's job is also the
    parent of other things (the runner's own `_writeback` clean-up job, the
    director's verify run), and none of those means a deploy went out."""
    name = normalize_kind(kind) if isinstance(kind, str) else ""
    return name == "server-deploy" or name.endswith("-redeploy")


def test_command(wrapper: str) -> str:
    """What a worker types to run one test: `wrapper` is the absolute path of
    the server's `TEST_WRAPPER` (production's has a space in it)."""
    return f'bash "{wrapper}" <command>'


test_command.__test__ = False       # a name pytest would otherwise collect


# How a job that reads `completed` really ended (`jobs.terminal_reason`).
_OK_REASONS = (None, "", "ok")
_TEST_LINE = re.compile(r"^DESK-TEST exit=(\d+) cmd=(.*)$")


# ── What may be ordered ─────────────────────────────────────────────────────


def normalize_kind(kind: Any) -> str:
    """`server_deploy` → `server-deploy`; a leading underscore is kept."""
    text = str(kind or "").strip().lower()
    lead = "_" if text.startswith("_") else ""
    return lead + text.lstrip("_").replace("_", "-")


def is_forbidden_kind(kind: Any) -> bool:
    name = normalize_kind(kind)
    if not name or name.startswith("_") or name in _FORBIDDEN_NAMES:
        return True
    if name.endswith("-redeploy"):
        return True
    return any(part in _FORBIDDEN_SEGMENTS for part in name.split("-"))


def validate_order(fields: dict[str, Any], *, allowed_kinds: Sequence[str],
                   sibling_ids: Collection[str], open_orders_on_item: int,
                   per_request_cap: int) -> list[str]:
    """Sentences saying why this order cannot be opened; empty when it can."""
    errors: list[str] = []
    kind = normalize_kind(fields.get("kind"))
    if is_forbidden_kind(kind):
        errors.append(f"`{kind}` may not be ordered from the Desk")
    elif kind not in allowed_kinds:
        errors.append(f"`{kind}` is not on this desk's list of work it can order "
                      f"({', '.join(allowed_kinds) or 'the list is empty'})")
    if not str(fields.get("title") or "").strip():
        errors.append("title is required")
    judged = kind not in NO_EVALUATOR_KINDS
    brief = str(fields.get("brief") or "").strip()
    if not brief or (judged and len(brief) < MIN_BRIEF):
        errors.append(f"a brief must stand alone — goal, context, constraints — and this one "
                      f"is under {MIN_BRIEF} characters")
    acceptance = fields.get("acceptance") or []
    if judged:
        if not isinstance(acceptance, list) or not [a for a in acceptance if str(a).strip()]:
            errors.append("acceptance needs at least one checkable criterion")
        elif len(acceptance) > rules.MAX_LIST:
            errors.append(f"acceptance has more than {rules.MAX_LIST} criteria; split the order")
        else:
            for n, entry in enumerate(acceptance, 1):
                if len(str(entry)) > rules.MAX_LIST_ITEM:
                    errors.append(f"acceptance criterion {n} is over {rules.MAX_LIST_ITEM} "
                                  f"characters; split it")
    lane = fields.get("lane") or "claude"
    if lane not in LANES:
        errors.append(f"lane must be one of {', '.join(LANES)}")
    focus = fields.get("eval_focus")
    if focus and focus not in EVAL_FOCUS:
        errors.append(f"eval_focus must be one of {', '.join(EVAL_FOCUS)}")
    unknown = [str(d) for d in (fields.get("depends_on") or []) if str(d) not in sibling_ids]
    if unknown:
        errors.append("depends_on names an order that is not part of this request: "
                      + ", ".join(unknown))
    if open_orders_on_item >= per_request_cap:
        errors.append(f"this request already has {per_request_cap} orders, which is the "
                      f"limit. If it still is not done, set it `needs_owner` and say in "
                      f"`blocked_reason` what is in the way")
    return errors


# ── What an order does next ─────────────────────────────────────────────────


@dataclass(frozen=True)
class Step:
    """`action` is one of: wait, start_worker, retry_worker, start_evaluator,
    retry_evaluator, pass, fail. `start_worker` on an evaluating order is the
    fix round and carries the findings."""
    action: str
    reason: str = ""
    findings: tuple[str, ...] = ()


def transient(job: Any) -> bool:
    """True when the job died for a reason that says nothing about the work."""
    if getattr(job, "terminal_reason", None) in TRANSIENT_REASONS:
        return True
    message = str(getattr(job, "error_message", "") or "").lower()
    # 143 = SIGTERM from a runner restart; "runner restarted" is what the
    # startup reconciliation writes on a row it found still `running`.
    return "exit code 143" in message or "runner restarted" in message


def attempts(order: Any, role: str) -> int:
    """How many jobs of this role the order has had in its current round."""
    return sum(1 for entry in (order.job_ids or [])
               if entry.get("role") == role and entry.get("round") == order.round)


def current_verdict(order: Any) -> str | None:
    """The verdict of THIS round, or None: a verdict left from round 1 says
    nothing about round 2."""
    if order.verdict not in VERDICTS:
        return None
    if (order.evidence or {}).get("verdict_round") != order.round:
        return None
    return order.verdict


def next_step(order: Any, *, worker_job: Any, eval_job: Any, deps_passed: bool,
              deps_failed: bool, deploy_dispatched: bool = False) -> Step:
    """Pure. What the tick should do with this order now. `worker_job` and
    `eval_job` are the order's current jobs (or None). `deploy_dispatched`:
    for a deploy order, whether its director job enqueued a deploy job."""
    if order.status == "queued":
        if deps_failed:
            # Left waiting it would count as alive for ever, and nothing
            # would wake the manager to re-plan.
            return Step("fail", "an order it depends on failed or was cancelled")
        if not deps_passed:
            return Step("wait", "waits on an earlier order")
        return Step("start_worker")

    if order.status == "running":
        if worker_job is None:
            return Step("fail", "its worker job cannot be found")
        if worker_job.status in _LIVE_JOB:
            return Step("wait")
        if worker_job.status == "cancelled":
            return Step("fail", "its worker job was cancelled")
        why = worker_job.terminal_reason or "error"
        deploy = order.kind in NO_EVALUATOR_KINDS
        if deploy and deploy_dispatched:
            # The deploy went out, however the director's own session ended
            # (a server deploy restarts the runner under it). Running a second
            # director would dispatch the same deploy again.
            return Step("pass")
        if worker_job.status == "completed":
            # `completed` is not `succeeded`: the runner records some sessions
            # that died (an API error on the last turn) as completed, with a
            # reason that says otherwise.
            ended_ok = worker_job.terminal_reason in _OK_REASONS
            if deploy:
                if ended_ok:
                    return Step("fail", "the deploy director did not dispatch a deploy")
                if worker_job.terminal_reason == "max_turns":
                    return Step("fail", "the deploy director ran out of turns")
            elif ended_ok or worker_job.terminal_reason == "max_turns":
                # Out of turns: whatever it pushed is judged, and the
                # evaluator's findings guide the fix round.
                return Step("start_evaluator")
        if transient(worker_job) or worker_job.status == "completed":
            what = ("was stopped from outside" if transient(worker_job)
                    else "ended without finishing")
            if attempts(order, "worker") < ATTEMPTS_PER_ROUND:
                return Step("retry_worker", f"the worker {what} ({why})")
            return Step("fail", f"the worker {what} twice ({why})")
        return Step("fail", f"the worker failed ({why})")

    if order.status == "evaluating":
        verdict = current_verdict(order)
        if verdict == "pass":
            return Step("pass")
        if verdict == "fail":
            cap = min(int(order.max_rounds or 1), MAX_ROUNDS_HARD)
            if order.round <= AUTO_FIX_ROUNDS and order.round < cap:
                return Step("start_worker", "the evaluator failed round "
                            f"{order.round}", tuple(str(f) for f in (order.findings or [])))
            return Step("fail", f"the evaluator failed it in round {order.round}")
        if eval_job is not None and eval_job.status in _LIVE_JOB:
            return Step("wait")
        if attempts(order, "evaluator") < ATTEMPTS_PER_ROUND:
            return Step("retry_evaluator", "the evaluator ended without a verdict")
        return Step("fail", "the evaluator ended twice without a verdict")

    return Step("wait")


# ── What the worker and the evaluator are told ──────────────────────────────


def _numbered(lines: Sequence[Any]) -> str:
    return "\n".join(f"{n}. {str(line).strip()}" for n, line in enumerate(lines or [], 1))


def worker_description(order: Any, *, request_title: str, request_body: str,
                       findings: Sequence[str], test_wrapper: str,
                       minutes: int | None = None, earlier: str = "") -> str:
    """The whole job description of a worker. A session sees its description
    and nothing else of the job, so this must stand alone. `test_wrapper` is
    the absolute path of the server's `TEST_WRAPPER`; `minutes` the wall-clock
    time its session has; `earlier` why a previous attempt at this same round
    did not finish (a retry is otherwise blind to it)."""
    parts = [
        f"Work order: {order.title}",
        f"Desk-Order: {order.id}",
        "",
        "You are the worker for one work order from a project manager on the owner's "
        "Project Desk. The brief below is the approved plan: do the work, do not ask for "
        "approval.",
        "",
        "## The owner's request",
        (request_title or "").strip(),
        "",
        (request_body or "").strip(),
        "",
        "## Brief",
        (order.brief or "").strip(),
    ]
    if order.acceptance:
        parts += ["", "## Acceptance criteria (a separate evaluator checks each one)",
                  _numbered(order.acceptance)]
    if findings:
        parts += ["", f"## Round {order.round}: the evaluator's findings",
                  "The previous round did not pass. Fix exactly these; do not start over.",
                  "\n".join(f"- {str(f).strip()}" for f in findings)]
    if earlier:
        parts += ["", "## An earlier attempt at this round did not finish",
                  f"What is on record: {earlier.strip()}. Its clone is gone. Anything it "
                  f"pushed is on the branch under the trailer `Desk-Order: {order.id}`: run "
                  "`git log` for it first and continue from there; do not redo what is "
                  "already pushed. If nothing was pushed, start from the brief, and "
                  "leave yourself time to push."]
    parts += [
        "",
        "## How this order is checked",
        f"- Every commit you make carries this trailer on its own line: "
        f"`Desk-Order: {order.id}`",
        "- Run each test or check through the Desk's test wrapper, in a Bash call of its "
        "own with nothing before or after it, so the result is on record:",
        f"  `{test_command(test_wrapper)}`",
        "  Give it the bare command. Anything with `cd`, `&&`, a pipe or a variable in "
        "front goes as one quoted shell line: `'cd frontend && npm test'`. It captures "
        "both output streams itself: add no redirection (`>`, `2>&1`) of your own.",
        "- Push before you finish: your clone is deleted afterwards.",
    ]
    if minutes:
        parts.append(
            f"- You have about {int(minutes)} minute{'' if int(minutes) == 1 else 's'} "
            "of wall clock in all, and a session "
            "that is cut off loses everything it has not pushed. Plan for it: targeted "
            "tests while you work, the whole suite once, the review, then push, with time "
            "to spare. If time runs short, stop adding: get what works reviewed and pushed, "
            "and say what is left.")
    return "\n".join(parts)


def _evidence_lines(evidence: dict[str, Any] | None) -> list[str]:
    tests = (evidence or {}).get("tests") or []
    if not tests:
        return ["- The worker recorded no test run."]
    lines = []
    for test in tests:
        tail = f": {test.get('tail')}" if test.get("tail") else ""
        line = f"- `{test.get('command')}` → exit {test.get('exit')}{tail}"
        if not test.get("wrapped"):
            # One plain call of the wrapper puts the command that ran on the
            # line. This line came about some other way, so read what the
            # shell was really given.
            line += (" — not one plain call of the Desk's test wrapper, so this line is "
                     f"only the worker's claim; its shell was given: `{test.get('ran') or '?'}`")
        lines.append(line)
    return lines


def evaluator_description(order: Any, *, request_title: str, request_body: str,
                          worker_job_id: str, evidence: dict[str, Any] | None,
                          review_outcome: str | None) -> str:
    """The whole job description of an evaluator."""
    evidence = evidence or {}
    parts = [
        f"Evaluate work order: {order.title}",
        f"Desk-Order: {order.id}",
        f"Job: {worker_job_id}",
        "",
        "Judge this work order against its acceptance criteria and record ONE verdict "
        "with `record_verdict`. You did not build it. Find its commits by the trailer "
        f"`Desk-Order: {order.id}` (or `Job: {worker_job_id}` on the GPT lane) and judge "
        "those commits, never whatever HEAD happens to be.",
        "",
        "## The owner's request",
        (request_title or "").strip(),
        "",
        (request_body or "").strip(),
        "",
        "## Acceptance criteria",
        _numbered(order.acceptance),
        "",
        f"## Round {order.round}",
        "## What is on record from the worker (commands it ran, not what it says)",
        *_evidence_lines(evidence),
        f"- Started from commit: {evidence.get('base_sha') or 'not recorded'}",
        f"- Commands the guard denied: {int(evidence.get('denied') or 0)}",
        f"- Second code review of its push: {review_outcome or 'not reviewed yet'}",
    ]
    if order.eval_focus:
        parts += ["", f"Focus: {order.eval_focus}"]
    return "\n".join(parts)


def deploy_description(target: str, *, order_id: Any = None) -> str:
    """The job description of a `deploy-director` job. The director reads its
    target — `server` or a project slug — from the START of its description,
    so nothing a manager or the owner typed goes into it: only the target
    from desk.yml and an id."""
    who = (f"work order {order_id}" if order_id is not None
           else "approved by the owner on the Project Desk")
    return f"{target} — deploy requested from the Project Desk ({who})"


# ── What the audit log proves ───────────────────────────────────────────────


_SHELL_OPERATOR = re.compile(r"^[();<>|&]+$")


def plain_wrapper_call(command: str, label: str, wrapper: str | None = None) -> bool:
    """Pure. Is `command` exactly ONE call of the Desk's test wrapper whose
    arguments are the `label` the DESK-TEST line carries? Only then is the
    line the script's own word about what ran.

    `wrapper` is the server's script, path and all; without it any path ending
    in `TEST_WRAPPER` is accepted. One `cd <one place> &&` may come first
    (it prints nothing a DESK-TEST line could be mistaken for, and most
    workers type one). Anything else — a
    typed line, any other command in front, a pipe behind, a command
    substitution anywhere, a file of the same name in the worker's clone —
    is not."""
    if "`" in command or "$(" in command:
        # A substitution runs BEFORE the wrapper and can print a forged line
        # first, with a label made to match. Checked on the raw text: a lexer
        # does not see every place a shell would run one.
        return False
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:                       # an unbalanced quote
        return False
    if (len(tokens) > 3 and tokens[0] == "cd" and tokens[2] == "&&"
            and tokens[1] != "-" and not _SHELL_OPERATOR.match(tokens[1])):
        tokens = tokens[3:]                  # `cd -` prints where it went; a plain cd does not
    if len(tokens) < 3 or tokens[0] != "bash":
        return False
    # The script is compared AS TYPED: the lexer has removed the quotes, and a
    # quoted `~` is not the home directory to a shell but a folder called `~`
    # in the clone. The brief gives the absolute path.
    script = tokens[1]
    if wrapper is not None:
        if script != wrapper:
            return False
    elif not script.endswith("/" + TEST_WRAPPER):
        return False
    # An ARGUMENT's leading `~/` is expanded by the shell before the script
    # sees it, so the label on the line holds the expanded path; compare like
    # with like. (Getting this wrong only makes an honest line read as a claim.)
    args = [os.path.expanduser(token) for token in tokens[2:]]
    if any(_SHELL_OPERATOR.match(token) for token in args):
        return False
    return " ".join(" ".join(args).split()) == " ".join(str(label).split())


def evidence_from_audit(events: Sequence[dict[str, Any]],
                        wrapper: str | None = None) -> dict[str, Any]:
    """Pure. What a worker job's audit log shows it actually ran: every Bash
    call whose output began with a DESK-TEST line, with the exit code on it.
    `ran` is what the shell was given. `wrapped` is true only for one plain
    call of the Desk's test wrapper (`plain_wrapper_call`; `wrapper` is the
    server's script) — the evaluator is shown `ran` for every other line. A
    line in the worker's prose is a claim and is ignored."""
    commands: dict[str, str] = {}
    tests: list[dict[str, Any]] = []
    base_sha: str | None = None
    denied = 0
    for event in events or []:
        kind = event.get("kind")
        if kind == "workspace_created":
            base_sha = event.get("base_sha") or base_sha
        elif kind == "guard_denied":
            denied += 1
        elif kind == "tool_use" and event.get("tool_name") == "Bash":
            command = (event.get("input") or {}).get("command") or ""
            # Only a call that names the wrapper or the marker can be a test
            # run: a `cat` of a file that happens to hold such a line is not.
            if (TEST_WRAPPER in command or "DESK-TEST" in command) \
                    and event.get("tool_use_id"):
                commands[event["tool_use_id"]] = command
        elif kind == "tool_result" and event.get("tool_use_id") in commands:
            lines = str(event.get("result_preview") or "").splitlines()
            found = _TEST_LINE.match(lines[0].strip()) if lines else None
            if found:
                command = commands[event["tool_use_id"]]
                label = found.group(2).strip()
                tail = rules.clip("\n".join(lines[1:]).strip(), 400) or ""
                tests.append({"command": label, "exit": int(found.group(1)),
                              "tail": tail, "ran": rules.clip(command, 300) or "",
                              "wrapped": plain_wrapper_call(command, label, wrapper)})
    return {"tests": tests, "base_sha": base_sha, "denied": denied}


# ── The words on the board ──────────────────────────────────────────────────


def superseded(order: Any, orders: Sequence[Any]) -> bool:
    """Pure. A FAILED order the manager has since re-planned around: another
    order of the same request, not cancelled, was opened after this one
    failed. Such a failure has been dealt with; it no longer says anything
    about where the request stands."""
    if order.status != "failed":
        return False
    ended = getattr(order, "finished_at", None) or getattr(order, "updated_at", None)
    if ended is None:
        return False
    ended = rules._aware(ended)
    for other in orders:
        opened = getattr(other, "created_at", None)
        if str(other.id) != str(order.id) and other.status != "cancelled" \
                and opened is not None and rules._aware(opened) >= ended:
            return True
    return False


def ready_to_verify(orders: Sequence[Any]) -> bool:
    """Pure. Is this request's work done as far as its orders can say:
    nothing open, something passed, and no failure that has not been
    re-planned around? Then the manager checks the request as a whole."""
    live = [o for o in orders if o.status != "cancelled" and not superseded(o, orders)]
    return bool(live) and all(o.status == "passed" for o in live)


def order_note(orders: Sequence[Any], now: datetime) -> str:
    """Where a request's orders stand, for its check note. Positions are
    1-based in the order the orders were opened. A failed order that was
    re-planned around is left out: the note describes its replacement."""
    if not orders:
        return ""
    total = len(orders)
    numbered = [(n, o) for n, o in enumerate(orders, 1)
                if o.status != "cancelled" and not superseded(o, orders)]
    if not numbered:
        return "all orders were cancelled"
    for n, order in numbered:
        if order.status == "failed":
            return (f"evaluator failed order {n} twice" if order.verdict == "fail"
                    else f"order {n} failed")
    if all(o.status == "passed" for _, o in numbered):
        return ("the order passed; being checked" if len(numbered) == 1
                else f"all {len(numbered)} orders passed; being checked")
    for n, order in numbered:
        if order.status in ("running", "evaluating"):
            doing = "running" if order.status == "running" else "being evaluated"
            note = f"order {n} of {total} {doing} {rules.humanize_age(order.updated_at, now)}"
            waiting = next((m for m, other in numbered
                            if other.status == "queued"
                            and str(order.id) in [str(d) for d in (other.depends_on or [])]),
                           None)
            return f"{note}; order {waiting} waits on it" if waiting else note
    first, order = next((n, o) for n, o in numbered if o.status == "queued")
    held = (getattr(order, "evidence", None) or {}).get("held")
    return f"order {first} of {total} waiting to start" + (f" ({held})" if held else "")
