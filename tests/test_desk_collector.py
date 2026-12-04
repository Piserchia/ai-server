"""The commit collector: `git log` of each desk's repos → `desk_commits`."""

from __future__ import annotations

import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.desk import collector
from src.desk.config import DeskSpec, Persona, RepoSpec

JOB_ID = "0b0e7c4e-8a53-4a1e-9d0b-6f1c2d3e4f50"


def _rec(sha, author, when, subject, body="") -> bytes:
    return f"{sha}\x1f{author}\x1f{when}\x1f{subject}\x1f{body}\x1e\n".encode()


def _desk(desk_id: str, *repos: RepoSpec) -> DeskSpec:
    return DeskSpec(id=desk_id, label=desk_id, projects=(desk_id,), primary=desk_id,
                    repos=tuple(repos), skill_prefixes=(), sources=(),
                    pm=Persona("P" + desk_id, "plain"), bench=(), seed=(), active=True)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "Dev", "GIT_AUTHOR_EMAIL": "dev@example.invalid",
                        "GIT_COMMITTER_NAME": "Dev", "GIT_COMMITTER_EMAIL": "dev@example.invalid",
                        "PATH": "/usr/bin:/bin:/opt/homebrew/bin", "HOME": str(cwd)})


@pytest.fixture
def repo(tmp_path) -> Path:
    path = tmp_path / "proj"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text("one")
    _git(path, "add", "a.txt")
    _git(path, "commit", "-q", "-m", "first commit")
    (path / "a.txt").write_text("two")
    _git(path, "commit", "-q", "-am", f"second commit\n\nWhy: because.\n\nJob: {JOB_ID}")
    return path


# ── parsing ─────────────────────────────────────────────────────────────────

def test_parse_git_log_basic():
    raw = (_rec("a" * 40, "Ann", "2026-12-01T10:00:00+00:00", "add chart",
                f"Why: asked.\n\nJob: {JOB_ID}\n")
           + _rec("b" * 40, "Bo", "2026-11-30T09:30:00-05:00", "fix | pipe \t tab"))
    rows = collector.parse_git_log(raw)
    assert [r["sha"] for r in rows] == ["a" * 40, "b" * 40]
    assert rows[0]["author"] == "Ann" and rows[0]["subject"] == "add chart"
    assert rows[0]["committed_at"] == datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    assert rows[0]["job_id"] == uuid.UUID(JOB_ID) and rows[0]["order_id"] is None
    assert rows[1]["committed_at"] == datetime(2026, 11, 30, 14, 30, tzinfo=timezone.utc)
    assert rows[1]["subject"] == "fix | pipe \t tab" and rows[1]["body"] is None
    assert rows[1]["job_id"] is None


def test_parse_git_log_tolerates_bad_bytes():
    raw = (b"c" * 40 + b"\x1fAuth\xff\xfeor\x1f2026-12-01T10:00:00+00:00\x1fsub\xffject\x1f\x1e\n"
           + b"not a record at all\x1e\n"
           + b"\x1e\n"
           + _rec("short", "X", "2026-12-01T10:00:00+00:00", "bad sha")
           + _rec("d" * 40, "X", "yesterday-ish", "bad date"))
    rows = collector.parse_git_log(raw)
    assert [r["sha"] for r in rows] == ["c" * 40]
    assert "sub" in rows[0]["subject"] and "ject" in rows[0]["subject"]


def test_parse_git_log_clips_long_fields():
    raw = _rec("e" * 40, "A" * 500, "2026-12-01T10:00:00+00:00", "s" * 5000, "b" * 9000)
    row = collector.parse_git_log(raw)[0]
    assert len(row["author"]) == 120
    assert len(row["subject"]) == 500
    assert len(row["body"]) == 4000


def test_parse_git_log_empty():
    assert collector.parse_git_log(b"") == []


# ── choosing a checkout ─────────────────────────────────────────────────────

def test_pick_repo_path_prefers_first_existing(tmp_path, repo):
    missing = tmp_path / "nope"
    plain = tmp_path / "plain"
    plain.mkdir()
    spec = RepoSpec("proj", (str(missing), str(plain), str(repo)), False)
    assert collector.pick_repo_path(spec) == repo
    assert collector.pick_repo_path(RepoSpec("x", (str(missing), str(plain)), False)) is None


# ── reading a real repo ─────────────────────────────────────────────────────

def test_read_repo_real_git(repo):
    commits, problem = collector.read_repo(RepoSpec("proj", (str(repo),), False))
    assert problem is None
    assert [c["subject"] for c in commits] == ["second commit", "first commit"]
    assert commits[0]["job_id"] == uuid.UUID(JOB_ID)
    assert "Why: because." in commits[0]["body"]
    assert commits[0]["committed_at"].tzinfo is not None


def test_read_repo_missing_path_is_a_problem():
    commits, problem = collector.read_repo(RepoSpec("ghost", ("/nonexistent/ghost",), True))
    assert commits == [] and problem == "no readable git checkout at any configured path"


def test_read_repo_timeout_is_a_problem_not_an_exception(repo):
    def slow(*a, **k):
        raise subprocess.TimeoutExpired(cmd="git", timeout=collector.GIT_TIMEOUT_S)

    commits, problem = collector.read_repo(RepoSpec("proj", (str(repo),), False), run=slow)
    assert commits == [] and "timed out" in problem


def test_read_repo_failed_fetch_still_reads_the_log(repo):
    # `fetch: true` on a repo with no remote: the fetch fails, the log still runs.
    commits, problem = collector.read_repo(RepoSpec("proj", (str(repo),), True))
    assert len(commits) == 2
    assert problem is not None and problem.startswith("git fetch failed")


def test_read_repo_bounds_the_log(repo):
    calls: list[list[str]] = []
    real = subprocess.run

    def spy(args, **kw):
        calls.append(list(args))
        return real(args, **kw)

    collector.read_repo(RepoSpec("proj", (str(repo),), False), run=spy)
    log = next(c for c in calls if "log" in c)
    assert "-n" in log and log[log.index("-n") + 1] == str(collector.MAX_COMMITS_PER_REPO)
    assert f"--since={collector.LOOKBACK_DAYS}.days" in log


def test_git_env_is_minimal_but_keeps_what_fetch_needs(monkeypatch):
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agent.sock")
    monkeypatch.setenv("WEB_AUTH_TOKEN", "must-not-leak")
    env = collector._git_env()
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["SSH_AUTH_SOCK"] == "/tmp/agent.sock"
    assert "WEB_AUTH_TOKEN" not in env and "POSTGRES_DSN" not in env


# ── the whole pass ──────────────────────────────────────────────────────────

class _Store:
    def __init__(self):
        self.rows: list[dict] = []
        self.events: list[tuple] = []

    async def add_commits(self, rows):
        new = [r for r in rows if (r["repo"], r["sha"]) not in
               {(x["repo"], x["sha"]) for x in self.rows}]
        self.rows.extend(new)
        return len(new)

    async def log_event(self, desk_id, actor, event, **kw):
        self.events.append((desk_id, actor, event, kw.get("data")))


async def test_collect_skips_unreadable_repo(repo, monkeypatch):
    fake = _Store()
    monkeypatch.setattr(collector, "store", fake)
    monkeypatch.setattr(collector, "_problem_days", {})
    desks = {
        "ghost": _desk("ghost", RepoSpec("ghost", ("/nonexistent/ghost",), False)),
        "proj": _desk("proj", RepoSpec("proj", (str(repo),), False)),
    }
    assert await collector.collect_once(desks) == {"ghost": 0, "proj": 2}
    assert {r["desk_id"] for r in fake.rows} == {"proj"}
    assert {r["repo"] for r in fake.rows} == {"proj"}
    assert fake.events == [("ghost", "tick", "collector_problem", {
        "repo": "ghost", "problem": "no readable git checkout at any configured path"})]
    # a second pass inserts nothing new and does not repeat the problem event today
    assert await collector.collect_once(desks) == {"ghost": 0, "proj": 0}
    assert len(fake.events) == 1


async def test_collect_survives_a_store_failure_for_one_desk(repo, monkeypatch):
    class _Flaky(_Store):
        async def add_commits(self, rows):
            if rows and rows[0]["desk_id"] == "bad":
                raise RuntimeError("boom")
            return await super().add_commits(rows)

    fake = _Flaky()
    monkeypatch.setattr(collector, "store", fake)
    monkeypatch.setattr(collector, "_problem_days", {})
    desks = {"bad": _desk("bad", RepoSpec("bad", (str(repo),), False)),
             "good": _desk("good", RepoSpec("good", (str(repo),), False))}
    assert await collector.collect_once(desks) == {"bad": 0, "good": 2}
