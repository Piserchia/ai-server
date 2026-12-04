"""`scripts/restart-runner-after-deploy.sh`: the runner is restarted only once
the deploy job that asked for it is no longer `running`.

Found live 2026-12-03: the deploy skill scheduled the restart with a fixed
`sleep 20`; a deploy session that went on working was killed by it, recorded
`failed`, announced as failed and re-run although the deploy had succeeded.

`psql`, `launchctl` and `id` are stubs on PATH: no database, no launchd.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "restart-runner-after-deploy.sh"
SKILL = REPO / "skills" / "server-deploy" / "SKILL.md"


def _stub(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _run(tmp_path: Path, answers: list[str], *, max_polls: int = 50,
         launchctl_exit: int = 0, log: Path | None = None,
         expect_exit: int = 0) -> tuple[list[str], str]:
    """Run the script with `psql` answering `answers` in turn (then repeating
    the last one; the answer `FAIL` exits 1 with no output). `sleep` is a
    stub that records and returns at once. Returns the trace of stub calls in
    order, and the script's own log."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    trace, state = tmp_path / "trace", tmp_path / "answers"
    state.write_text("\n".join(answers) + "\n")
    _stub(bin_dir / "psql", f'''
echo "psql $* | connect=$PGCONNECT_TIMEOUT | $PGOPTIONS" >> "{trace}"
n=$(grep -c "^psql" "{trace}")
ans=$(sed -n "${{n}}p" "{state}"); [ -z "$ans" ] && ans=$(tail -1 "{state}")
[ "$ans" = "FAIL" ] && exit 1
echo " $ans "
''')
    _stub(bin_dir / "launchctl", f'echo "launchctl $*" >> "{trace}"\nexit {launchctl_exit}\n')
    _stub(bin_dir / "sleep", f'echo "sleep $*" >> "{trace}"\n')
    _stub(bin_dir / "id", 'echo 501\n')
    log = log or (tmp_path / "log")
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "RESTART_POLL_S": "7", "RESTART_SETTLE_S": "3",
        "RESTART_MAX_POLLS": str(max_polls), "RESTART_DB": "never_a_real_db",
        "RESTART_LOG": str(log), "HOME": str(tmp_path),
    }
    done = subprocess.run(["/bin/bash", str(SCRIPT)], env=env, capture_output=True,
                          text=True, timeout=30)
    assert done.returncode == expect_exit, done.stderr
    lines = trace.read_text().splitlines() if trace.exists() else []
    return lines, (log.read_text() if log.exists() else "")


def _kinds(trace: list[str]) -> list[str]:
    return [" ".join(line.split()[:2]) if line.startswith("sleep") else line.split()[0]
            for line in trace]


def test_the_runner_restarts_only_after_the_deploy_job_has_finished(tmp_path):
    trace, log = _run(tmp_path, ["1", "1", "0"])
    # two waits, then "finished", the settle pause, a SECOND look, then the restart
    assert _kinds(trace) == ["psql", "sleep 7", "psql", "sleep 7", "psql", "sleep 3", "psql",
                             "launchctl"]
    assert trace[-1] == "launchctl kickstart -k gui/501/com.assistant.runner"
    assert "deploy job finished" in log


def test_it_asks_about_every_way_a_deploy_job_can_be_recorded(tmp_path):
    trace, _ = _run(tmp_path, ["0"])
    asked = trace[0]
    assert asked.startswith("psql -X never_a_real_db -tAc ")
    assert "status='running'" in asked
    for form in ("'server-deploy'", "'server_deploy'", "resolved_skill='server-deploy'"):
        assert form in asked            # a `task`-kind deploy is known only by its skill


def test_a_database_that_hangs_cannot_hold_the_restart_for_ever(tmp_path):
    trace, _ = _run(tmp_path, ["0"])
    assert "| connect=5 |" in trace[0] and "statement_timeout=5000" in trace[0]


def test_a_retry_that_started_during_the_pause_is_waited_for(tmp_path):
    # The job failed by itself and the escalation started a second deploy job
    # while the script was pausing: restarting now would kill that one.
    trace, _ = _run(tmp_path, ["1", "0", "1", "1", "0", "0"])
    assert _kinds(trace) == ["psql", "sleep 7", "psql", "sleep 3", "psql",   # finished? no: a retry
                             "psql", "sleep 7", "psql", "sleep 3", "psql", "launchctl"]


def test_it_still_restarts_when_the_job_never_finishes(tmp_path):
    # The new code is pulled and the web and bot already run it: a hung
    # session must not leave the runner on the old code for ever.
    trace, log = _run(tmp_path, ["1"], max_polls=4)
    assert [k for k in _kinds(trace) if k != "sleep 7"] == ["psql"] * 4 + ["launchctl"]
    assert "max wait" in log


def test_it_waits_the_full_time_when_the_database_cannot_be_asked(tmp_path):
    # An answer it cannot read is not "finished".
    trace, _ = _run(tmp_path, ["FAIL"], max_polls=3)
    assert [k for k in _kinds(trace) if k != "sleep 7"] == ["psql"] * 3 + ["launchctl"]


def test_the_log_says_it_started_and_how_launchctl_answered(tmp_path):
    _, log = _run(tmp_path, ["0"], launchctl_exit=113)
    lines = log.splitlines()
    assert "started" in lines[0]
    assert "launchctl exited 113" in lines[-1]


def test_a_second_instance_does_not_restart_the_runner_twice(tmp_path):
    (tmp_path / "runner-restart.lock").mkdir()
    trace, log = _run(tmp_path, ["0"])
    assert "launchctl" not in _kinds(trace)
    assert "another instance" in log
    assert (tmp_path / "runner-restart.lock").is_dir()      # not its lock to remove


def test_a_stale_lock_is_taken_over(tmp_path):
    lock = tmp_path / "runner-restart.lock"
    lock.mkdir()
    old = __import__("time").time() - 20 * 60
    os.utime(lock, (old, old))
    trace, _ = _run(tmp_path, ["0"])
    assert _kinds(trace)[-1] == "launchctl" and not lock.exists()


def test_the_lock_is_released_and_a_missing_log_directory_does_not_stop_the_restart(tmp_path):
    trace, _ = _run(tmp_path, ["0"])
    assert _kinds(trace)[-1] == "launchctl" and not (tmp_path / "runner-restart.lock").exists()
    other = tmp_path / "second"
    other.mkdir()
    trace, log = _run(other, ["0"], log=other / "no" / "such" / "dir" / "log")
    assert _kinds(trace)[-1] == "launchctl" and log == ""


def test_the_deploy_skill_uses_the_script_and_no_fixed_delay():
    body = SKILL.read_text()
    # the whole list is grouped before it is backgrounded: in bash an ungrouped
    # `cd … && nohup … &` keeps the caller waiting for the script's whole life
    assert ('{ cd "$SRV" && nohup bash scripts/restart-runner-after-deploy.sh; } '
            '>/dev/null 2>&1 &') in body
    assert "sleep 20 && launchctl" not in body
    # the stash step names the file as it is spelled in the repository
    assert (REPO / "docs" / "TROUBLESHOOTING.md").exists()
    assert "docs/TROUBLESHOOTING.md" in body and "docs/Troubleshooting.md" not in body


def test_the_script_is_executable_shell_with_no_pipenv():
    text = SCRIPT.read_text()
    assert text.startswith("#!/usr/bin/env bash")
    assert "pipenv" not in text
    assert os.access(SCRIPT, os.X_OK)
