"""
Regression tests for the lapsed-login session shape.

From ~2026-11-23 the server's Claude login had lapsed. Every session's
bundled CLI emitted one TextBlock — "Not logged in · Please run /login" —
and a ResultMessage with is_error set, all-zero usage and duration_api_ms=0.
`_run_in_process` failed loudly only on "is_error AND no text", and the
CLI's own banner counts as text, so every job (all 44 schedule rows, a week
of them) was recorded `completed` with terminal_reason=error. The schedule
table and schedule-monitor read green; only the credential canary noticed.
Flag case: job 44c396ae (atlas-cio, 2026-11-30 19:49Z).

The fix uses the typed signal, not a regex for the wording: an errored
session that consumed no tokens did no work, whatever the CLI printed.
The login wording maps to `auth_expired`, which is not escalated (a bigger
model cannot log in either).

Run: pipenv run pytest tests/test_login_lapse.py -v
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.runner.result_capture import (
    ResultCapture,
    errored_without_work,
    should_escalate,
    terminal_reason_for_exception,
)

# Verbatim from job 44c396ae's audit log (the CLI's only text block).
LOGIN_BANNER = "Not logged in · Please run /login"
ZERO_USAGE = {"input_tokens": 0, "output_tokens": 0,
              "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}


class TestErroredWithoutWork:
    def test_error_with_zero_usage_is_no_work(self):
        cap = ResultCapture(is_error=True, usage=dict(ZERO_USAGE), duration_api_ms=0)
        assert errored_without_work(cap) is True

    def test_error_after_real_work_is_not_no_work(self):
        # A session that spent tokens and then errored did real work; whether
        # it counts as a success stays the existing rules' decision.
        cap = ResultCapture(is_error=True, usage={"input_tokens": 900, "output_tokens": 40})
        assert errored_without_work(cap) is False

    def test_error_with_absent_usage_but_api_time_is_not_no_work(self):
        # capture_result_message turns a missing usage dict into {}, which
        # reads as empty; API time proves a model call ran (review #2).
        cap = ResultCapture(is_error=True, usage={}, duration_api_ms=1500)
        assert errored_without_work(cap) is False

    def test_success_with_zero_usage_is_not_flagged_here(self):
        # Short chat replies can report all-zero usage; the empty-success
        # trap (served_model_violation) owns that shape, not this check.
        cap = ResultCapture(is_error=False, usage=dict(ZERO_USAGE))
        assert errored_without_work(cap) is False


class TestLoginMapping:
    @pytest.mark.parametrize("exc, expected", [
        (RuntimeError(f"session error (success): {LOGIN_BANNER}"), "auth_expired"),
        (RuntimeError("session error (error_during_execution): Please run /login"), "auth_expired"),
        # Anchored to the session's own raise text: a tool or git error that
        # merely mentions logging in is infrastructure, not the server login.
        (RuntimeError("workspace creation failed: gh: not logged in, run gh auth login"), "error"),
    ])
    def test_exception_mapping(self, exc, expected):
        assert terminal_reason_for_exception(exc) == expected


class TestShouldEscalate:
    @pytest.mark.parametrize("reason", [
        "auth_expired", "account_on_hold", "oauth_revoked", "billing_error",
    ])
    def test_account_state_failures_do_not_escalate(self, reason):
        assert should_escalate(reason) is False

    @pytest.mark.parametrize("reason", ["error", "api_error", "timeout", "max_turns"])
    def test_ordinary_failures_still_escalate(self, reason):
        assert should_escalate(reason) is True


class TestSessionRaises:
    async def test_login_banner_session_fails_as_auth_expired(self, monkeypatch, fake_redis):
        from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock
        from src.runner import session

        msgs = [
            AssistantMessage(content=[TextBlock(text=LOGIN_BANNER)], model="<synthetic>"),
            ResultMessage(subtype="success", duration_ms=19500, duration_api_ms=0,
                          is_error=True, num_turns=1, session_id="s",
                          usage=dict(ZERO_USAGE), result=LOGIN_BANNER),
        ]

        class FakeClient:
            def __init__(self, options=None):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def query(self, prompt):
                pass

            async def receive_response(self):
                for m in msgs:
                    yield m

        monkeypatch.setattr(session, "ClaudeSDKClient", FakeClient)
        monkeypatch.setattr(session, "redis", fake_redis)
        with pytest.raises(RuntimeError) as ei:
            await session._run_in_process("login-lapse-" + "1" * 8, "p",
                                          SimpleNamespace(model="claude-opus-5"))
        assert terminal_reason_for_exception(ei.value) == "auth_expired"


MAIN = Path(__file__).parent.parent / "src" / "runner" / "main.py"


class TestGenericFailureBranchGatesEscalation:
    def test_generic_handler_consults_should_escalate(self):
        # The `except Exception` branch of _process_job is where a raised
        # session lands; it must ask should_escalate before _maybe_escalate.
        tree = ast.parse(MAIN.read_text())
        process_job = next(n for n in ast.walk(tree)
                           if isinstance(n, ast.AsyncFunctionDef) and n.name == "_process_job")
        handler = next(n for n in ast.walk(process_job)
                       if isinstance(n, ast.ExceptHandler)
                       and isinstance(n.type, ast.Name) and n.type.id == "Exception")
        src = ast.unparse(handler)
        assert "should_escalate(" in src
        assert src.index("should_escalate(") < src.rindex("_maybe_escalate(")

    def test_account_state_gate_still_fails_the_task(self):
        # The early return skips _maybe_escalate, whose level 3 is the only
        # writer of a failed task + dependents cascade + task DM; the gate
        # must run that terminal step itself or a plan task hangs (review #1).
        tree = ast.parse(MAIN.read_text())
        process_job = next(n for n in ast.walk(tree)
                           if isinstance(n, ast.AsyncFunctionDef) and n.name == "_process_job")
        gate = next(n for n in ast.walk(process_job)
                    if isinstance(n, ast.If) and "should_escalate(" in ast.unparse(n.test))
        assert "_fail_task_terminal(" in ast.unparse(gate)


class TestFailTaskTerminal:
    async def test_task_linked_job_cascades_fails_and_notifies(self, monkeypatch):
        from src.runner import main, plans
        calls = []

        async def fake_cascade(job):
            calls.append(("cascade", job.id))
            return 1

        async def fake_set(task_id, status):
            calls.append(("status", task_id, status))

        async def fake_notify(task_id, kind, **fields):
            calls.append(("notify", task_id, kind, fields.get("text")))

        monkeypatch.setattr(plans, "fail_dependents_of", fake_cascade)
        monkeypatch.setattr(main, "_set_task_status", fake_set)
        monkeypatch.setattr(main, "_notify_task", fake_notify)
        job = SimpleNamespace(id="j1", task_id="t1")
        await main._fail_task_terminal(job, "run claude login")
        assert calls == [("cascade", "j1"), ("status", "t1", "failed"),
                         ("notify", "t1", "failed", "run claude login")]

    async def test_job_without_task_touches_nothing(self, monkeypatch):
        from src.runner import main, plans

        async def boom(*a, **k):
            raise AssertionError("must not be called")

        monkeypatch.setattr(plans, "fail_dependents_of", boom)
        monkeypatch.setattr(main, "_set_task_status", boom)
        monkeypatch.setattr(main, "_notify_task", boom)
        await main._fail_task_terminal(SimpleNamespace(id="j2", task_id=None), "x")
