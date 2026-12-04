"""`scripts/desk-test.sh`: how a work order's worker runs a test so that the
result is on record (Project Desk phase 2).

The script exists because of the workspace guard: any `>` in a command —
`2>&1` included — counts as a write, and a command that has one AND names a
path under the production checkout is refused. A project that keeps its
virtualenv in place (`projects/<slug>/.venv`) names such a path in every test
command. So the worker's command carries no redirection: the script captures
both streams itself.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from src.desk import orders
from src.runner import guards

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / orders.TEST_WRAPPER


def _run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True,
                          cwd=cwd, timeout=30)


def test_the_first_line_is_the_real_exit_code_and_the_command_that_ran():
    done = _run("sh", "-c", "echo out; echo err 1>&2; exit 3")
    lines = done.stdout.splitlines()
    assert lines[0] == "DESK-TEST exit=3 cmd=sh -c echo out; echo err 1>&2; exit 3"
    assert lines[1:] == ["out", "err"]              # both streams, after the line
    assert done.stderr == ""
    # Always 0: a non-zero exit would put the shell's own error text above the line.
    assert done.returncode == 0
    found = orders._TEST_LINE.match(lines[0])
    assert found and int(found.group(1)) == 3


def test_a_passing_command_reads_exit_0_and_only_the_last_five_lines_follow():
    done = _run("sh", "-c", "for n in 1 2 3 4 5 6 7 8 9; do echo line $n; done")
    lines = done.stdout.splitlines()
    assert lines[0].startswith("DESK-TEST exit=0 cmd=sh -c for n in")
    assert lines[1:] == [f"line {n}" for n in (5, 6, 7, 8, 9)]


def test_one_quoted_argument_is_a_shell_line(tmp_path):
    (tmp_path / "sub").mkdir()
    done = _run("cd sub && pwd && false", cwd=tmp_path)
    lines = done.stdout.splitlines()
    assert lines[0] == "DESK-TEST exit=1 cmd=cd sub && pwd && false"
    assert lines[1].endswith("/sub")


def test_one_argument_that_is_a_program_is_run_as_a_program(tmp_path):
    tool = tmp_path / "dir with space" / "check"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\necho checked\nexit 4\n")
    tool.chmod(0o755)
    done = _run(str(tool))
    assert done.stdout.splitlines() == [f"DESK-TEST exit=4 cmd={tool}", "checked"]


def test_a_command_that_does_not_exist_is_a_failure_on_the_line():
    done = _run("no-such-program-xyz", "--version")
    assert done.stdout.splitlines()[0].startswith("DESK-TEST exit=127 cmd=no-such-program-xyz")


def test_a_line_break_in_the_command_cannot_split_the_line():
    done = _run("echo one\necho two")
    assert done.stdout.splitlines()[0] == "DESK-TEST exit=0 cmd=echo one echo two"


def test_a_failing_test_cannot_hide_behind_a_pipe():
    # Second review: `… | tail -20` used to read exit 0, on a line counted as genuine.
    done = _run('sh -c "echo 3 failed; exit 1" | tail -20')
    lines = done.stdout.splitlines()
    assert lines[0].startswith("DESK-TEST exit=1 cmd=") and lines[1] == "3 failed"


def test_a_variable_in_front_of_the_command_is_set_not_run():
    # moneymachine's test command has this shape; it used to read exit 127.
    done = _run("DESK_PROBE=bar", "sh", "-c", 'test "$DESK_PROBE" = bar && echo set')
    lines = done.stdout.splitlines()
    assert lines[0].startswith("DESK-TEST exit=0 cmd=DESK_PROBE=bar sh -c ") and lines[1] == "set"


@pytest.mark.parametrize("args", [("cd", "sub"), ("export", "A=1"), ("source", "x.sh")])
def test_a_shell_word_as_the_command_is_refused_with_how_to_say_it(args, tmp_path):
    # `bash desk-test.sh cd dashboard && pytest` is two commands to the shell:
    # the wrapper got `cd dashboard`, and pytest's exit code went nowhere.
    (tmp_path / "sub").mkdir()
    done = _run(*args, cwd=tmp_path)
    assert done.returncode == 2 and "DESK-TEST" not in done.stdout
    assert "quote the whole line" in done.stdout


@pytest.mark.skipif(shutil.which("zsh") is None, reason="needs zsh")
def test_a_shell_line_also_runs_when_the_script_is_started_with_zsh():
    # Third look: `$BASH` is empty there, and the shell line read exit 126.
    done = subprocess.run(["zsh", str(SCRIPT), "false | cat"], capture_output=True, text=True,
                          timeout=30)
    assert done.stdout.splitlines()[0] == "DESK-TEST exit=1 cmd=false | cat"


def test_no_command_is_a_usage_error_and_no_evidence():
    done = _run()
    assert done.returncode == 2 and "DESK-TEST" not in done.stdout and "usage" in done.stdout


@pytest.mark.parametrize("root", [
    Path("/Users/someone/Library/Application Support/ai-server"),     # production: a space
    Path("/srv/ai-server"),
])
def test_the_guard_lets_a_wrapped_test_name_a_path_under_production(root):
    # Review M16, against the real guard. The old idiom is the control: it must
    # still be refused, or this test proves nothing.
    workspace = root / "volumes" / "workspaces" / "job-1"
    python = f'"{root}/projects/props/.venv/bin/python" -m pytest -q'
    wrapped = orders.test_command(str(root / orders.TEST_WRAPPER)).replace("<command>", python)
    assert guards.bash_violation(wrapped, workspace, roots=[root]) is None
    for old in (f'( {python} ) > /tmp/desk-test.log 2>&1; echo "DESK-TEST exit=$? cmd=x"',
                f'out=$( {python} 2>&1 ); echo "DESK-TEST exit=$? cmd=x"'):
        assert guards.bash_violation(old, workspace, roots=[root]) is not None


def test_the_command_a_worker_is_given_has_no_redirection_in_it():
    command = orders.test_command("/srv/ai server/scripts/desk-test.sh")
    assert command == 'bash "/srv/ai server/scripts/desk-test.sh" <command>'
    assert ">" not in command.replace("<command>", "")
