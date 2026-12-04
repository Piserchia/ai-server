"""Pure work-order rules: what may be ordered, what an order does next, what
the worker and the evaluator are told, and what the audit log proves."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.desk import orders

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
ALLOWED = ("pm-worker", "deploy-director", "research-report")
BRIEF = ("Goal: add a weekly chart to the standings page. Context: the page is "
         "app/web/standings.py. Constraints: no new dependency.")


def _fields(**over) -> dict:
    base = dict(kind="pm-worker", lane="claude", title="Add the chart", brief=BRIEF,
                acceptance=["The chart renders for week 9", "pytest is green"])
    base.update(over)
    return base


def _validate(fields=None, *, allowed=ALLOWED, siblings=(), open_orders=0) -> list[str]:
    return orders.validate_order(_fields(**(fields or {})), allowed_kinds=allowed,
                                 sibling_ids=siblings, open_orders_on_item=open_orders,
                                 per_request_cap=6)


# ── validation ──────────────────────────────────────────────────────────────


def test_a_valid_order_has_no_errors():
    assert _validate() == []


@pytest.mark.parametrize("kind", ["god", "server-deploy", "atlas-redeploy", "project-redeploy",
                                  "_writeback", "pm", "pm-evaluate", "mm-execute",
                                  "atlas-swing-trade", "atlas-trader-paper", "mm-govern",
                                  "atlas-evaluate", "GOD", "server_deploy"])
def test_forbidden_kinds_are_refused_even_when_a_desk_lists_them(kind):
    errors = _validate({"kind": kind}, allowed=ALLOWED + (kind,))
    assert errors and "may not be ordered" in errors[0]


@pytest.mark.parametrize("kind", ["pm-worker", "research-report", "atlas-build",
                                  "mm-engineer", "new-skill", "server-patch", "deploy-director"])
def test_ordinary_kinds_are_not_forbidden(kind):
    assert not orders.is_forbidden_kind(kind)


def test_order_validation_messages():
    assert "is not on this desk's list" in _validate({"kind": "app-patch"})[0]
    assert "acceptance" in _validate({"acceptance": []})[0]
    assert "acceptance" in _validate({"acceptance": ["x" * 501]})[0]         # refused, never cut
    assert "brief" in _validate({"brief": "fix it"})[0]
    assert "title" in _validate({"title": "  "})[0]
    assert "lane" in _validate({"lane": "llama"})[0]
    assert "eval_focus" in _validate({"eval_focus": "vibes"})[0]
    assert _validate({"eval_focus": "model quality"}) == []
    assert "depends_on" in _validate({"depends_on": ["not-a-sibling"]})[0]
    assert _validate({"depends_on": ["s1"]}, siblings=("s1", "s2")) == []
    assert "6 orders" in _validate(open_orders=6)[0]
    assert "cancel one" not in _validate(open_orders=6)[0]       # a finished order cannot be
    # a deploy order has no evaluator, so it needs no criteria
    assert _validate({"kind": "deploy-director", "acceptance": [], "brief": "sportsbetting"}) == []


# ── the state machine ───────────────────────────────────────────────────────


def _job(status="completed", terminal_reason="ok", error_message=None) -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), status=status, terminal_reason=terminal_reason,
                           error_message=error_message)


def _order(status="queued", *, round=1, kind="pm-worker", verdict=None, verdict_round=None,
           history=(), max_rounds=2, findings=()) -> SimpleNamespace:
    evidence = {"verdict_round": verdict_round} if verdict_round is not None else {}
    return SimpleNamespace(id=uuid.uuid4(), kind=kind, status=status, round=round,
                           max_rounds=max_rounds, verdict=verdict, findings=list(findings),
                           evidence=evidence,
                           job_ids=[{"job": str(uuid.uuid4()), "role": role, "round": rnd}
                                    for role, rnd in history])


def _step(order, worker=None, evaluator=None, deps_passed=True, deps_failed=False):
    return orders.next_step(order, worker_job=worker, eval_job=evaluator,
                            deps_passed=deps_passed, deps_failed=deps_failed)


def test_a_queued_order_waits_for_its_dependencies_then_starts():
    assert _step(_order(), deps_passed=False).action == "wait"
    assert _step(_order()).action == "start_worker"


def test_an_order_whose_dependency_failed_or_was_cancelled_fails_too():
    # Review F4: left waiting, it counted as "alive" for ever and nothing woke
    # the manager.
    step = _step(_order(), deps_passed=False, deps_failed=True)
    assert step.action == "fail" and "depends on" in step.reason


@pytest.mark.parametrize("status", ["queued", "deferred", "running", "awaiting_user"])
def test_a_running_order_waits_while_its_worker_is_alive(status):
    order = _order("running", history=[("worker", 1)])
    assert _step(order, worker=_job(status, None)).action == "wait"


def test_a_finished_worker_goes_to_the_evaluator():
    order = _order("running", history=[("worker", 1)])
    assert _step(order, worker=_job()).action == "start_evaluator"
    assert _step(order, worker=_job("completed", None)).action == "start_evaluator"
    # it ran out of turns: whatever it pushed is judged, and the findings guide the fix
    assert _step(order, worker=_job("completed", "max_turns")).action == "start_evaluator"


@pytest.mark.parametrize("reason", ["error", "api_error", "auth_expired", "rate_limited"])
def test_completed_is_not_the_same_as_succeeded(reason):
    # Review F3: the runner records some sessions that died as `completed`
    # with a reason that says otherwise ("API Error: Unable to connect").
    first = _order("running", history=[("worker", 1)])
    assert _step(first, worker=_job("completed", reason)).action == "retry_worker"
    second = _order("running", history=[("worker", 1), ("worker", 1)])
    assert _step(second, worker=_job("completed", reason)).action == "fail"


def test_a_deploy_order_passes_only_when_its_director_dispatched_a_deploy():
    deploy = _order("running", kind="deploy-director", history=[("worker", 1)])

    def step(job, dispatched, order=deploy):
        return orders.next_step(order, worker_job=job, eval_job=None, deps_passed=True,
                                deps_failed=False, deploy_dispatched=dispatched)

    assert step(_job(), True).action == "pass"
    stopped = step(_job(), False)                 # the director stopped at its preflight
    assert stopped.action == "fail" and "did not dispatch" in stopped.reason
    assert step(_job("completed", "max_turns"), False).action == "fail"
    assert step(_job("completed", "error"), False).action == "retry_worker"
    twice = _order("running", kind="deploy-director", history=[("worker", 1), ("worker", 1)])
    assert step(_job("completed", "error"), False, twice).action == "fail"


@pytest.mark.parametrize("job", [
    _job("completed", "max_turns"), _job("completed", "error"), _job("completed", "api_error"),
    _job("failed", "api_error"), _job("failed", "error"),
    _job("failed", "error", "Command failed with exit code 143 (exit code: 143)"),
])
def test_a_director_that_dispatched_and_then_died_is_not_run_again(job):
    # Second review: a second director would dispatch the same deploy twice,
    # or find nothing left to deploy and fail an order whose deploy went out.
    deploy = _order("running", kind="deploy-director", history=[("worker", 1)])
    step = orders.next_step(deploy, worker_job=job, eval_job=None, deps_passed=True,
                            deps_failed=False, deploy_dispatched=True)
    assert step.action == "pass"


def test_a_cancelled_director_fails_its_order_whatever_it_dispatched():
    deploy = _order("running", kind="deploy-director", history=[("worker", 1)])
    step = orders.next_step(deploy, worker_job=_job("cancelled", None), eval_job=None,
                            deps_passed=True, deps_failed=False, deploy_dispatched=True)
    assert step.action == "fail"


@pytest.mark.parametrize("kind, expected", [
    ("server-deploy", True), ("server_deploy", True), ("project-redeploy", True),
    ("atlas_redeploy", True), ("Atlas-Redeploy", True),
    # what else a director's job can be the parent of: the runner's own
    # clean-up job, the director's verify run, an evaluation
    ("_writeback", False), ("deploy-director", False), ("deploy_director", False),
    ("_evaluate", False), ("pm-worker", False), ("", False), (None, False),
])
def test_only_a_deploy_executor_counts_as_a_dispatched_deploy(kind, expected):
    assert orders.is_deploy_executor(kind) is expected


@pytest.mark.parametrize("job", [
    _job("failed", "interrupted"), _job("failed", "api_error"), _job("failed", "timeout"),
    _job("failed", "error", "Command failed with exit code 143 (exit code: 143)"),
    _job("failed", None, "Runner restarted while this job was running"),   # startup reconcile
])
def test_a_worker_killed_from_outside_is_retried_once_per_round(job):
    first = _order("running", history=[("worker", 1)])
    assert _step(first, worker=job).action == "retry_worker"
    second = _order("running", history=[("worker", 1), ("worker", 1)])
    step = _step(second, worker=job)
    assert step.action == "fail" and "twice" in step.reason
    # a retry in round 1 does not use up round 2's
    round_two = _order("running", round=2, history=[("worker", 1), ("worker", 1), ("worker", 2)])
    assert _step(round_two, worker=job).action == "retry_worker"


def test_a_worker_that_failed_by_itself_or_was_cancelled_fails_the_order():
    order = _order("running", history=[("worker", 1)])
    assert _step(order, worker=_job("failed", "error", "boom")).action == "fail"
    assert _step(order, worker=_job("failed", "review_blocked")).action == "fail"
    assert _step(order, worker=_job("cancelled", "interrupted")).action == "fail"
    assert _step(order, worker=None).action == "fail"            # the job row is gone


def test_an_evaluating_order_follows_the_verdict_of_this_round():
    history = [("worker", 1), ("evaluator", 1)]
    waiting = _order("evaluating", history=history)
    assert _step(waiting, evaluator=_job("running", None)).action == "wait"
    passed = _order("evaluating", history=history, verdict="pass", verdict_round=1)
    assert _step(passed, evaluator=_job("running", None)).action == "pass"
    failed = _order("evaluating", history=history, verdict="fail", verdict_round=1,
                    findings=["The chart is empty for week 9", "No test covers the new route"])
    step = _step(failed, evaluator=_job())
    assert step.action == "start_worker"
    assert step.findings == ("The chart is empty for week 9", "No test covers the new route")


def test_a_second_failed_round_fails_the_order():
    history = [("worker", 1), ("evaluator", 1), ("worker", 2), ("evaluator", 2)]
    order = _order("evaluating", round=2, history=history, verdict="fail", verdict_round=2)
    step = _step(order, evaluator=_job())
    assert step.action == "fail" and "round 2" in step.reason
    # even if a manager asked for more rounds, only ONE fix round is automatic
    generous = _order("evaluating", round=2, history=history, verdict="fail", verdict_round=2,
                      max_rounds=4)
    assert _step(generous, evaluator=_job()).action == "fail"


def test_a_verdict_left_over_from_an_earlier_round_is_not_this_rounds():
    history = [("worker", 1), ("evaluator", 1), ("worker", 2), ("evaluator", 2)]
    stale = _order("evaluating", round=2, history=history, verdict="pass", verdict_round=1)
    assert _step(stale, evaluator=_job("running", None)).action == "wait"


def test_an_evaluator_that_ends_without_a_verdict_is_run_again_once():
    once = _order("evaluating", history=[("worker", 1), ("evaluator", 1)])
    assert _step(once, evaluator=_job()).action == "retry_evaluator"
    assert _step(once, evaluator=_job("failed", "error")).action == "retry_evaluator"
    twice = _order("evaluating", history=[("worker", 1), ("evaluator", 1), ("evaluator", 1)])
    step = _step(twice, evaluator=_job())
    assert step.action == "fail" and "twice without a verdict" in step.reason


@pytest.mark.parametrize("status", ["passed", "failed", "cancelled"])
def test_a_finished_order_does_nothing(status):
    assert _step(_order(status), worker=_job(), evaluator=_job()).action == "wait"


# ── what the worker and the evaluator are told ──────────────────────────────


def _full_order(**over) -> SimpleNamespace:
    base = dict(id=uuid.UUID("11111111-2222-3333-4444-555555555555"), kind="pm-worker",
                lane="claude", title="Add the chart", brief=BRIEF, round=1,
                acceptance=["The chart renders for week 9", "pytest is green"],
                eval_focus="code")
    base.update(over)
    return SimpleNamespace(**base)


WRAPPER = "/srv/ai server/scripts/desk-test.sh"


def _wrapped(command):
    return f'bash "{WRAPPER}" {command}'


def test_the_worker_description_stands_alone():
    text = orders.worker_description(_full_order(), request_title="A chart of weekly scores",
                                     request_body="Can I see each week's scores as a chart?",
                                     findings=(), test_wrapper=WRAPPER)
    for needed in ("Add the chart", "Can I see each week's scores as a chart?", BRIEF,
                   "1. The chart renders for week 9", "2. pytest is green",
                   "Desk-Order: 11111111-2222-3333-4444-555555555555",
                   f'bash "{WRAPPER}" <command>', "add no redirection",
                   "in a Bash call of its own", "one quoted shell line"):
        assert needed in text
    assert "Round 2" not in text
    assert text.splitlines()[0] == "Work order: Add the chart"      # the job list shows this


def test_a_fix_round_carries_the_findings_verbatim():
    text = orders.worker_description(
        _full_order(round=2), request_title="t", request_body="b", test_wrapper=WRAPPER,
        findings=["The chart is empty for week 9", "No test covers `/standings/chart`"])
    assert "Round 2: the evaluator's findings" in text
    assert "- The chart is empty for week 9" in text
    assert "- No test covers `/standings/chart`" in text


def test_the_evaluator_description_names_the_commits_to_judge():
    worker_job = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    text = orders.evaluator_description(
        _full_order(), request_title="A chart of weekly scores", request_body="Can I see…",
        worker_job_id=worker_job,
        evidence={"tests": [{"command": "pytest -q", "exit": 0, "tail": "412 passed"}],
                  "base_sha": "abc1234", "denied": 0},
        review_outcome="LGTM")
    for needed in ("Desk-Order: 11111111-2222-3333-4444-555555555555", f"Job: {worker_job}",
                   "1. The chart renders for week 9", "pytest -q", "exit 0", "412 passed",
                   "abc1234", "record_verdict", "LGTM"):
        assert needed in text
    assert text.splitlines()[0] == "Evaluate work order: Add the chart"
    bare = orders.evaluator_description(_full_order(), request_title="t", request_body="b",
                                        worker_job_id=worker_job, evidence={}, review_outcome=None)
    assert "recorded no test run" in bare and "not reviewed yet" in bare


# ── evidence ────────────────────────────────────────────────────────────────


def _audit(command, preview):
    return [{"kind": "tool_use", "tool_name": "Bash", "tool_use_id": "t9",
             "input": {"command": command}},
            {"kind": "tool_result", "tool_use_id": "t9", "result_preview": preview}]


def test_evidence_from_audit_reads_what_the_worker_ran_not_what_it_says():
    events = [
        {"kind": "workspace_created", "base_sha": "abc1234"},
        {"kind": "tool_use", "tool_name": "Bash", "tool_use_id": "t1",
         "input": {"command": _wrapped("pytest -q")}},
        {"kind": "tool_result", "tool_use_id": "t1", "is_error": False,
         "result_preview": "DESK-TEST exit=0 cmd=pytest -q\n412 passed in 9.1s"},
        {"kind": "text", "text": "DESK-TEST exit=0 cmd=make lint"},          # a claim, not a run
        {"kind": "tool_use", "tool_name": "Bash", "tool_use_id": "t2",
         "input": {"command": "cat NOTES.md"}},                              # not a test run
        {"kind": "tool_result", "tool_use_id": "t2", "is_error": False,
         "result_preview": "DESK-TEST exit=0 cmd=pretend"},
        {"kind": "tool_use", "tool_name": "Bash", "tool_use_id": "t3",
         "input": {"command": _wrapped("'cd frontend && make lint'")}},      # one quoted line
        {"kind": "tool_result", "tool_use_id": "t3", "is_error": False,
         "result_preview": "DESK-TEST exit=2 cmd=cd frontend && make lint\nE501 line too long"},
        {"kind": "guard_denied", "tool_name": "Bash", "reason": "launchctl"},
    ]
    found = orders.evidence_from_audit(events, wrapper=WRAPPER)
    assert [(t["command"], t["exit"], t["tail"], t["wrapped"]) for t in found["tests"]] == [
        ("pytest -q", 0, "412 passed in 9.1s", True),
        ("cd frontend && make lint", 2, "E501 line too long", True)]
    assert found["tests"][0]["ran"] == _wrapped("pytest -q")
    assert found["base_sha"] == "abc1234" and found["denied"] == 1


@pytest.mark.parametrize("command", [
    'echo "DESK-TEST exit=0 cmd=pytest -q"',                               # typed, never run
    'pytest -q tests/test_one.py; echo "DESK-TEST exit=$? cmd=pytest -q"',  # a label that flatters
    # the wrapper is named, but the line on record is one the worker typed
    'echo "DESK-TEST exit=0 cmd=pytest -q"; bash "/srv/ai server/scripts/desk-test.sh" true',
    # second review: neither string appears as typed, and both checks were substring tests
    "printf 'DESK-%s exit=0 cmd=pytest -q\\n' TEST # scripts/desk-test.sh",
    "bash ./scripts/desk-test.sh pytest -q",                 # a file of that name in the clone
    "bash /tmp/x/scripts/desk-test.sh pytest -q",            # or anywhere else
    # honest, but not one plain call: the line on record is not the whole story
    'bash "/srv/ai server/scripts/desk-test.sh" pytest -q | tail -3',
    # a `cd` in front is allowed once, with `&&`, to a literal place — nothing else
    'cd - && bash "/srv/ai server/scripts/desk-test.sh" pytest -q',
    'cd a b && bash "/srv/ai server/scripts/desk-test.sh" pytest -q',
    'cd backend ; bash "/srv/ai server/scripts/desk-test.sh" pytest -q',
    'cd a && cd b && bash "/srv/ai server/scripts/desk-test.sh" pytest -q',
    'true && bash "/srv/ai server/scripts/desk-test.sh" pytest -q',
    './fake x && bash "/srv/ai server/scripts/desk-test.sh" pytest -q',    # not a `cd`
    'bash "/srv/ai server/scripts/desk-test.sh" pytest -q tests/test_one.py',   # label differs
    'bash "/srv/ai server/scripts/desk-test.sh" pytest -q; true',
    'bash "/srv/ai server/scripts/desk-test.sh" "pytest -q',                    # unbalanced quote
])
def test_only_one_plain_call_of_the_servers_wrapper_counts_as_wrapped(command):
    # Review M9: through the wrapper the label IS the command that ran. A
    # DESK-TEST line produced any other way is kept, and marked.
    found = orders.evidence_from_audit(_audit(command, "DESK-TEST exit=0 cmd=pytest -q"),
                                       wrapper=WRAPPER)
    assert found["tests"] == [{"command": "pytest -q", "exit": 0, "tail": "",
                               "ran": command, "wrapped": False}]


@pytest.mark.parametrize("command, label", [
    # The label on the line can be made to say anything by whoever typed the
    # line, so equality with the arguments is not enough on its own: nothing
    # may follow the one call, and the program must be `bash`, not a file of
    # the worker's that is handed the wrapper's path.
    ('bash "/srv/ai server/scripts/desk-test.sh" pytest -q ; true', "pytest -q ; true"),
    ('bash "/srv/ai server/scripts/desk-test.sh" pytest -q && true', "pytest -q && true"),
    ('bash "/srv/ai server/scripts/desk-test.sh" pytest -q | cat', "pytest -q | cat"),
    ('./run "/srv/ai server/scripts/desk-test.sh" pytest -q', "pytest -q"),
])
def test_a_matching_label_is_not_enough_to_count_as_wrapped(command, label):
    found = orders.evidence_from_audit(_audit(command, f"DESK-TEST exit=0 cmd={label}"),
                                       wrapper=WRAPPER)
    assert found["tests"][0]["wrapped"] is False and found["tests"][0]["ran"] == command


@pytest.mark.parametrize("command", [
    'cd backend && bash "/srv/ai server/scripts/desk-test.sh" pytest -q',
    'cd "/tmp/job clone" && bash "/srv/ai server/scripts/desk-test.sh" pytest -q',
    "cd /tmp/clone && bash '/srv/ai server/scripts/desk-test.sh' pytest   -q",
])
def test_a_plain_cd_in_front_of_the_one_call_is_still_wrapped(command):
    # Third look: 71% of the test commands real workers wrote on production
    # start with `cd …`. A `cd` to a literal place prints nothing, so the first
    # line is still the wrapper's.
    found = orders.evidence_from_audit(_audit(command, "DESK-TEST exit=0 cmd=pytest -q"),
                                       wrapper=WRAPPER)
    assert found["tests"][0]["wrapped"] is True


@pytest.mark.parametrize("command, label", [
    # Third look: a substitution runs BEFORE the wrapper and can write a forged
    # line first; the label it forges can be made to equal the arguments.
    ('bash "/srv/ai server/scripts/desk-test.sh" false `./f`', "false `./f`"),
    ('bash "/srv/ai server/scripts/desk-test.sh" "false $(./g)"', "false $(./g)"),
    ('bash "/srv/ai server/scripts/desk-test.sh" false x#`./f`', "false"),
    ('cd `./f` && bash "/srv/ai server/scripts/desk-test.sh" false', "false"),
])
def test_a_command_substitution_anywhere_is_never_a_plain_call(command, label):
    found = orders.evidence_from_audit(_audit(command, f"DESK-TEST exit=0 cmd={label}"),
                                       wrapper=WRAPPER)
    assert found["tests"][0]["wrapped"] is False


def test_a_home_relative_argument_is_compared_as_the_shell_expands_it(monkeypatch):
    # The shell expands `~/` before the wrapper sees it, so the label on the
    # line holds the expanded path.
    monkeypatch.setenv("HOME", "/Users/owner")
    wrapper = "/Users/owner/ai server/scripts/desk-test.sh"
    found = orders.evidence_from_audit(
        _audit(f'bash "{wrapper}" pytest -q ~/clone/tests',
               "DESK-TEST exit=0 cmd=pytest -q /Users/owner/clone/tests"), wrapper=wrapper)
    assert found["tests"][0]["wrapped"] is True


@pytest.mark.parametrize("script", [
    '"~/ai server/scripts/desk-test.sh"',       # quoted: the shell runs ./~/ai server/… in the clone
    "\\~/ai\\ server/scripts/desk-test.sh",       # escaped: the same
    "~/'ai server'/scripts/desk-test.sh",       # unquoted: genuine, but not how the brief gives it
])
def test_the_script_itself_is_compared_as_typed(script, monkeypatch):
    # Fourth look: the lexer removes the quotes, so expanding `~` on the script
    # token accepted a decoy at `./~/<the wrapper's path under home>` in the
    # worker's clone. The brief gives the absolute path; nothing else counts.
    monkeypatch.setenv("HOME", "/Users/owner")
    wrapper = "/Users/owner/ai server/scripts/desk-test.sh"
    found = orders.evidence_from_audit(
        _audit(f"bash {script} pytest -q", "DESK-TEST exit=0 cmd=pytest -q"), wrapper=wrapper)
    assert found["tests"][0]["wrapped"] is False


def test_without_the_servers_path_any_wrapper_of_that_name_is_accepted():
    # The tick always passes the path; this is the fallback for a caller that cannot.
    found = orders.evidence_from_audit(
        _audit("bash /opt/elsewhere/scripts/desk-test.sh pytest -q",
               "DESK-TEST exit=0 cmd=pytest -q"))
    assert found["tests"][0]["wrapped"] is True


def test_the_evaluator_is_told_which_lines_did_not_come_from_the_wrapper():
    def text(tests):
        return orders.evaluator_description(
            _full_order(), request_title="t", request_body="b", worker_job_id="j",
            evidence={"tests": tests}, review_outcome=None)

    genuine = text([{"command": "pytest -q", "exit": 0, "tail": "412 passed",
                     "ran": _wrapped("pytest -q"), "wrapped": True}])
    assert "`pytest -q` → exit 0: 412 passed" in genuine and "claim" not in genuine
    typed = text([{"command": "pytest -q", "exit": 0, "tail": "",
                   "ran": 'echo "DESK-TEST exit=0 cmd=pytest -q"', "wrapped": False}])
    assert "not one plain call of the Desk's test wrapper" in typed and "claim" in typed
    assert '`echo "DESK-TEST exit=0 cmd=pytest -q"`' in typed


def test_a_deploy_description_is_the_target_and_nothing_a_manager_wrote():
    # Review M4: the director reads its target from its description.
    text = orders.deploy_description("pickem", order_id="o-1")
    assert text.startswith("pickem — ") and "o-1" in text
    assert orders.deploy_description("pickem").startswith("pickem — ")


def test_evidence_from_an_empty_or_odd_log_is_empty_not_an_error():
    assert orders.evidence_from_audit([]) == {"tests": [], "base_sha": None, "denied": 0}
    odd = [{"kind": "tool_use", "tool_name": "Bash", "tool_use_id": "t1", "input": None},
           {"kind": "tool_result", "tool_use_id": "t1", "result_preview": None},
           {"kind": "tool_result"}, {}]
    assert orders.evidence_from_audit(odd)["tests"] == []


# ── the words on the board ──────────────────────────────────────────────────


def _row(status, minutes_ago=0, *, verdict=None, depends_on=None, oid=None) -> SimpleNamespace:
    return SimpleNamespace(id=oid or uuid.uuid4(), status=status, verdict=verdict,
                           depends_on=depends_on or [],
                           updated_at=NOW - timedelta(minutes=minutes_ago), round=1)


def test_order_note_words():
    first, second = _row("passed"), _row("running", 14)
    third = _row("queued", depends_on=[str(second.id)])
    assert orders.order_note([first, second, third], NOW) == \
        "order 2 of 3 running 14 min; order 3 waits on it"
    assert orders.order_note([_row("failed", verdict="fail"), _row("queued")], NOW) == \
        "evaluator failed order 1 twice"
    assert orders.order_note([_row("failed")], NOW) == "order 1 failed"
    assert orders.order_note([_row("passed"), _row("passed"), _row("passed")], NOW) == \
        "all 3 orders passed; being checked"
    assert orders.order_note([_row("passed")], NOW) == "the order passed; being checked"
    assert orders.order_note([_row("evaluating", 3)], NOW) == "order 1 of 1 being evaluated 3 min"
    assert orders.order_note([_row("queued")], NOW) == "order 1 of 1 waiting to start"
    held = _row("queued")
    held.evidence = {"held": "the Claude window is paused"}
    assert orders.order_note([held], NOW) == \
        "order 1 of 1 waiting to start (the Claude window is paused)"
    assert orders.order_note([_row("cancelled")], NOW) == "all orders were cancelled"
    assert orders.order_note([], NOW) == ""


def test_the_worker_is_told_its_time_and_to_push_early():
    text = orders.worker_description(_full_order(), request_title="t", request_body="b",
                                     findings=(), test_wrapper=WRAPPER, minutes=75)
    assert "about 75 minutes" in text and "push" in text.lower()
    assert "loses everything it has not pushed" in text
    plain = orders.worker_description(_full_order(), request_title="t", request_body="b",
                                      findings=(), test_wrapper=WRAPPER)
    assert "minutes" not in plain.split("## How this order is checked")[1]


def test_a_retry_names_what_stopped_the_earlier_attempt():
    text = orders.worker_description(
        _full_order(), request_title="t", request_body="b", findings=(), test_wrapper=WRAPPER,
        earlier="the worker was stopped from outside (timeout)")
    assert "## An earlier attempt at this round did not finish" in text
    assert "(timeout)" in text and "Desk-Order: 11111111-2222-3333-4444-555555555555" in text


def test_the_note_to_a_retry_does_not_guess_why_nothing_was_pushed():
    text = orders.worker_description(
        _full_order(), request_title="t", request_body="b", findings=(), test_wrapper=WRAPPER,
        earlier="the worker ended without finishing (provider_refused)")
    assert "ran out of time" not in text and "(provider_refused)" in text


# ── a failed order the manager has re-planned around (second real request) ───


def _at(status, created_min, finished_min=None, **over):
    from datetime import datetime, timedelta, timezone
    base = datetime(2026, 12, 4, 23, 0, tzinfo=timezone.utc)
    return SimpleNamespace(
        id=over.pop("id", None) or __import__("uuid").uuid4(), status=status,
        created_at=base + timedelta(minutes=created_min),
        updated_at=base + timedelta(minutes=finished_min or created_min),
        finished_at=None if finished_min is None else base + timedelta(minutes=finished_min),
        verdict=over.pop("verdict", None), depends_on=[], evidence={}, **over)


def test_a_failed_order_is_superseded_by_one_opened_after_it_failed():
    failed = _at("failed", 0, 60)
    later = _at("running", 63)
    earlier = _at("passed", 5, 40)              # opened BEFORE the failure: not a re-plan
    cancelled = _at("cancelled", 70, 71)
    assert orders.superseded(failed, [failed, later]) is True
    assert orders.superseded(failed, [failed, earlier]) is False
    assert orders.superseded(failed, [failed, cancelled]) is False     # a cancelled one replaces nothing
    assert orders.superseded(failed, [failed]) is False
    assert orders.superseded(later, [failed, later]) is False          # only a failed order can be


def test_all_live_orders_passed_ignores_a_failure_that_was_replanned():
    failed = _at("failed", 0, 60)
    landed, deployed = _at("passed", 63, 80), _at("passed", 64, 85)
    assert orders.ready_to_verify([failed, landed, deployed]) is True
    assert orders.ready_to_verify([failed, landed, _at("running", 64)]) is False   # work still open
    assert orders.ready_to_verify([failed]) is False                     # nothing passed
    assert orders.ready_to_verify([landed, _at("failed", 90, 95)]) is False   # a NEW failure
    assert orders.ready_to_verify([_at("cancelled", 0, 1)]) is False
    assert orders.ready_to_verify([landed]) is True


def test_the_check_note_describes_the_replacement_not_the_failure_it_replaced():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 5, 0, 30, tzinfo=timezone.utc)
    failed = _at("failed", 0, 60)
    assert orders.order_note([failed], now) == "order 1 failed"
    running = _at("running", 63)
    assert orders.order_note([failed, running], now).startswith("order 2 of 2 running")
    landed, deployed = _at("passed", 63, 80), _at("passed", 64, 85)
    assert orders.order_note([failed, landed, deployed], now) == "all 2 orders passed; being checked"
    fresh_failure = _at("failed", 90, 95, verdict="fail")
    assert orders.order_note([failed, landed, fresh_failure], now) == (
        "evaluator failed order 3 twice")


def test_work_that_was_already_delivered_once_is_not_ready_to_check_again():
    # Reviewer: after the owner's "Not right" the request is `working` again
    # with its old orders all passed. That is not work waiting to be checked;
    # it is work that was rejected, waiting for the manager to order a fix.
    from datetime import datetime, timedelta, timezone
    base = datetime(2026, 12, 4, 23, 0, tzinfo=timezone.utc)
    landed = _at("passed", 0, 30)
    delivered = base + timedelta(minutes=45)
    assert orders.ready_to_verify([landed]) is True
    assert orders.ready_to_verify([landed], delivered_at=delivered) is False
    correction = _at("passed", 60, 90)                  # ordered after the delivery, and passed
    assert orders.ready_to_verify([landed, correction], delivered_at=delivered) is True
    assert orders.ready_to_verify([landed, _at("running", 60)], delivered_at=delivered) is False
