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


def _run(tmp_path: Path, answers: list[str], *, max_polls: int = 50) -> tuple[list[str], str]:
    """Run the script with `psql` answering `answers` in turn (then repeating
    the last one; the answer `FAIL` exits 1 with no output). Returns the trace
    of stub calls in order, and the script's own log."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    trace, state = tmp_path / "trace", tmp_path / "answers"
    state.write_text("\n".join(answers) + "\n")
    _stub(bin_dir / "psql", f'''
echo "psql $*" >> "{trace}"
n=$(grep -c "^psql" "{trace}")
ans=$(sed -n "${{n}}p" "{state}"); [ -z "$ans" ] && ans=$(tail -1 "{state}")
[ "$ans" = "FAIL" ] && exit 1
echo " $ans "
''')
    _stub(bin_dir / "launchctl", f'echo "launchctl $*" >> "{trace}"\n')
    _stub(bin_dir / "id", 'echo 501\n')
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "RESTART_POLL_S": "0.01", "RESTART_SETTLE_S": "0",
        "RESTART_MAX_POLLS": str(max_polls), "RESTART_DB": "never_a_real_db",
        "RESTART_LOG": str(tmp_path / "log"), "HOME": str(tmp_path),
    }
    done = subprocess.run(["/bin/bash", str(SCRIPT)], env=env, capture_output=True,
                          text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    lines = trace.read_text().splitlines() if trace.exists() else []
    log = (tmp_path / "log").read_text() if (tmp_path / "log").exists() else ""
    return lines, log


def test_the_runner_restarts_only_after_the_deploy_job_has_finished(tmp_path):
    trace, log = _run(tmp_path, ["1", "1", "1", "0"])
    kinds = [line.split()[0] for line in trace]
    assert kinds == ["psql", "psql", "psql", "psql", "launchctl"]
    assert trace[-1] == "launchctl kickstart -k gui/501/com.assistant.runner"
    assert "deploy job finished" in log


def test_it_asks_about_running_server_deploy_jobs_in_the_named_database(tmp_path):
    trace, _ = _run(tmp_path, ["0"])
    assert trace[0].startswith("psql never_a_real_db -tAc ")
    assert "status='running'" in trace[0] and "server-deploy" in trace[0]


def test_it_still_restarts_when_the_job_never_finishes(tmp_path):
    # The new code is pulled and the web and bot already run it: a hung
    # session must not leave the runner on the old code for ever.
    trace, log = _run(tmp_path, ["1"], max_polls=4)
    assert [line.split()[0] for line in trace] == ["psql"] * 4 + ["launchctl"]
    assert "max wait" in log


def test_it_waits_the_full_time_when_the_database_cannot_be_asked(tmp_path):
    # An answer it cannot read is not "finished".
    trace, _ = _run(tmp_path, ["FAIL"], max_polls=3)
    assert [line.split()[0] for line in trace] == ["psql"] * 3 + ["launchctl"]


def test_the_deploy_skill_uses_the_script_and_no_fixed_delay():
    body = SKILL.read_text()
    assert "scripts/restart-runner-after-deploy.sh" in body
    assert "sleep 20 && launchctl" not in body
    # the stash step names the file as it is spelled in the repository
    assert (REPO / "docs" / "TROUBLESHOOTING.md").exists()
    assert "docs/TROUBLESHOOTING.md" in body and "docs/Troubleshooting.md" not in body


def test_the_script_is_executable_shell_with_no_pipenv():
    text = SCRIPT.read_text()
    assert text.startswith("#!/usr/bin/env bash")
    assert "pipenv" not in text
    assert os.access(SCRIPT, os.X_OK)
