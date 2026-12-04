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

import re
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

TEST_IDIOM = ('( <cmd> ) > /tmp/desk-test.log 2>&1; echo "DESK-TEST exit=$? cmd=<cmd>"; '
              'tail -5 /tmp/desk-test.log')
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
        errors.append(f"this request already has {per_request_cap} orders, which is the limit; "
                      f"cancel one or finish the request")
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
    return "exit code 143" in str(getattr(job, "error_message", "") or "")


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
              deps_failed: bool) -> Step:
    """Pure. What the tick should do with this order now. `worker_job` and
    `eval_job` are the order's current jobs (or None)."""
    if order.status == "queued":
        if deps_failed:
            return Step("wait", "an order it depends on failed")
        if not deps_passed:
            return Step("wait", "waits on an earlier order")
        return Step("start_worker")

    if order.status == "running":
        if worker_job is None:
            return Step("fail", "its worker job cannot be found")
        if worker_job.status in _LIVE_JOB:
            return Step("wait")
        if worker_job.status == "completed":
            return Step("pass") if order.kind in NO_EVALUATOR_KINDS else Step("start_evaluator")
        if worker_job.status == "cancelled":
            return Step("fail", "its worker job was cancelled")
        why = worker_job.terminal_reason or "error"
        if transient(worker_job):
            if attempts(order, "worker") < ATTEMPTS_PER_ROUND:
                return Step("retry_worker", f"the worker was stopped from outside ({why})")
            return Step("fail", f"the worker was stopped from outside twice ({why})")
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
                       findings: Sequence[str]) -> str:
    """The whole job description of a worker. A session sees its description
    and nothing else of the job, so this must stand alone."""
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
    parts += [
        "",
        "## How this order is checked",
        f"- Every commit you make carries this trailer on its own line: "
        f"`Desk-Order: {order.id}`",
        "- Run each test or check through this idiom, so the result is on record:",
        f"  `{TEST_IDIOM}`",
        "- Push before you finish: your clone is deleted afterwards.",
    ]
    return "\n".join(parts)


def _evidence_lines(evidence: dict[str, Any] | None) -> list[str]:
    tests = (evidence or {}).get("tests") or []
    if not tests:
        return ["- The worker recorded no test run."]
    lines = []
    for test in tests:
        tail = f": {test.get('tail')}" if test.get("tail") else ""
        lines.append(f"- `{test.get('command')}` → exit {test.get('exit')}{tail}")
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


def deploy_description(target: str, *, request_title: str, order_id: Any = None) -> str:
    """The job description of a `deploy-director` job. The director reads its
    target — `server` or a project slug — from the START of its description."""
    title = " ".join((request_title or "").split())
    who = (f"work order {order_id}" if order_id is not None
           else "approved by the owner on the Project Desk")
    return f"{target} — deploy requested from the Project Desk for “{title}” ({who})"


# ── What the audit log proves ───────────────────────────────────────────────


def evidence_from_audit(events: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Pure. What a worker job's audit log shows it actually ran: every Bash
    call that used the DESK-TEST idiom, with the exit code its own shell
    printed. A line in the worker's prose is a claim and is ignored."""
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
            if "DESK-TEST" in command and event.get("tool_use_id"):
                commands[event["tool_use_id"]] = command
        elif kind == "tool_result" and event.get("tool_use_id") in commands:
            lines = str(event.get("result_preview") or "").splitlines()
            found = _TEST_LINE.match(lines[0].strip()) if lines else None
            if found:
                tail = rules.clip("\n".join(lines[1:]).strip(), 400) or ""
                tests.append({"command": found.group(2).strip(), "exit": int(found.group(1)),
                              "tail": tail})
    return {"tests": tests, "base_sha": base_sha, "denied": denied}


# ── The words on the board ──────────────────────────────────────────────────


def order_note(orders: Sequence[Any], now: datetime) -> str:
    """Where a request's orders stand, for its check note. Positions are
    1-based in the order the orders were opened."""
    if not orders:
        return ""
    total = len(orders)
    numbered = [(n, o) for n, o in enumerate(orders, 1) if o.status != "cancelled"]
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
