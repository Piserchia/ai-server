"""
The commit collector: read `git log` from each desk's repos into `desk_commits`.

Most of the owner's work never touches the job queue — it is typed into a
terminal and pushed. Git history is the one record every project keeps, so
the Desk's activity feed, the standup trigger and the PMs' "what shipped"
all read it from here.

Read-only towards the repos: `git fetch` (refs only, when the desk config
allows it) and `git log`. A repo that cannot be read — missing, not a git
checkout, blocked by macOS privacy controls, slow — is skipped with one
ledger event a day and never stops the others.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from src.desk import rules, store
from src.desk.config import DeskSpec, RepoSpec
from src.desk.store import LedgerUnavailable

logger = logging.getLogger(__name__)

GIT_TIMEOUT_S = 20
MAX_COMMITS_PER_REPO = 200
LOOKBACK_DAYS = 45
# sha, author name, committer date (strict ISO 8601), subject, body — fields
# separated by US (0x1f), records by RS (0x1e): neither occurs in commit text.
LOG_FORMAT = "%H%x1f%an%x1f%cI%x1f%s%x1f%b%x1e"

_MAX_AUTHOR = 120
_MAX_SUBJECT = 500
_MAX_BODY = 4000
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")

# (repo name, problem) → the day it was last written to the ledger. Process
# memory only: after a restart a standing problem is reported once more.
_problem_days: dict[tuple[str, str], date] = {}


def _uuid_or_none(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


def parse_git_log(raw: bytes) -> list[dict[str, Any]]:
    """Pure. Records produced with LOG_FORMAT → dicts. A record that is not
    five fields, has no 40-hex sha or no parseable date is dropped; bytes that
    are not UTF-8 are replaced, never raised on."""
    rows: list[dict[str, Any]] = []
    for record in raw.decode("utf-8", errors="replace").split("\x1e"):
        record = record.lstrip("\n")
        if not record.strip():
            continue
        parts = record.split("\x1f", 4)
        if len(parts) != 5:
            continue
        sha, author, when, subject, body = parts
        if not _SHA_RE.match(sha):
            continue
        try:
            committed_at = datetime.fromisoformat(when.strip())
        except ValueError:
            continue
        if committed_at.tzinfo is None:
            committed_at = committed_at.replace(tzinfo=timezone.utc)
        trailers = rules.parse_trailers(body)
        rows.append({
            "sha": sha,
            "author": (author.strip()[:_MAX_AUTHOR] or None),
            "committed_at": committed_at.astimezone(timezone.utc),
            "subject": subject.strip()[:_MAX_SUBJECT] or "(no subject)",
            "body": (body.strip()[:_MAX_BODY] or None),
            "job_id": _uuid_or_none(trailers.get("job")),
            "order_id": _uuid_or_none(trailers.get("desk-order")),
        })
    return rows


def pick_repo_path(repo: RepoSpec) -> Path | None:
    """The first configured path that is a readable git checkout, or None."""
    for candidate in repo.paths:
        path = Path(candidate)
        try:
            if path.is_dir() and (path / ".git").exists():
                return path
        except OSError:              # PermissionError under macOS privacy controls
            continue
    return None


def _git_env() -> dict[str, str]:
    # Only what git and its credential helpers need — never the runner's secrets.
    keep = ("PATH", "HOME", "LANG", "TMPDIR", "SSH_AUTH_SOCK")
    env = {k: v for k, v in os.environ.items() if k in keep}
    env.setdefault("PATH", "/usr/bin:/bin:/opt/homebrew/bin")
    env["GIT_TERMINAL_PROMPT"] = "0"       # never block on a credential prompt
    return env


def _first_line(data: bytes | None) -> str:
    text = (data or b"").decode("utf-8", errors="replace").strip()
    return text.splitlines()[0][:200] if text else "no output"


def log_refs(repo_path: Path, run: Callable[..., Any] = subprocess.run) -> list[str]:
    """Which refs to read: the remote's default branch when the checkout has
    one (what has been pushed), plus HEAD (what is checked out)."""
    def ok(*args: str) -> str | None:
        done = run(["git", *args], cwd=repo_path, capture_output=True,
                   timeout=GIT_TIMEOUT_S, env=_git_env())
        if done.returncode != 0:
            return None
        return (done.stdout or b"").decode("utf-8", errors="replace").strip() or None

    remote = ok("symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if remote is None:
        for guess in ("origin/main", "origin/master"):
            if ok("rev-parse", "--verify", "--quiet", guess):
                remote = guess
                break
    return [remote, "HEAD"] if remote else ["HEAD"]


def read_repo(repo: RepoSpec, *,
              run: Callable[..., Any] = subprocess.run) -> tuple[list[dict[str, Any]], str | None]:
    """(commits, problem). Never raises: anything that goes wrong is returned
    as one sentence. A failed fetch is a problem but the log is still read."""
    path = pick_repo_path(repo)
    if path is None:
        return [], "no readable git checkout at any configured path"
    problem: str | None = None
    try:
        if repo.fetch:
            fetched = run(["git", "fetch", "--quiet", "--no-tags", "origin"], cwd=path,
                          capture_output=True, timeout=GIT_TIMEOUT_S, env=_git_env())
            if fetched.returncode != 0:
                problem = f"git fetch failed: {_first_line(fetched.stderr)}"
        logged = run(
            ["git", "log", "-n", str(MAX_COMMITS_PER_REPO), f"--since={LOOKBACK_DAYS}.days",
             f"--format={LOG_FORMAT}", *log_refs(path, run)],
            cwd=path, capture_output=True, timeout=GIT_TIMEOUT_S, env=_git_env())
    except subprocess.TimeoutExpired:
        return [], f"git timed out after {GIT_TIMEOUT_S} s"
    except OSError as exc:
        return [], f"git could not run: {exc}"
    if logged.returncode != 0:
        return [], f"git log failed: {_first_line(logged.stderr)}"
    return parse_git_log(logged.stdout or b""), problem


async def _note_problem(desk_id: str, repo_name: str, problem: str) -> None:
    today = datetime.now(timezone.utc).date()
    key = (repo_name, problem)
    if _problem_days.get(key) == today:
        return
    _problem_days[key] = today
    logger.warning("desk collector: %s/%s: %s", desk_id, repo_name, problem)
    await store.log_event(desk_id, "tick", "collector_problem",
                          data={"repo": repo_name, "problem": problem})


async def collect_once(desks: Mapping[str, DeskSpec]) -> dict[str, int]:
    """One pass over every desk's repos. Returns {desk_id: commits inserted}.
    Git runs in a worker thread so the runner's event loop never waits on it.
    `LedgerUnavailable` propagates (the caller stops the tick); any other
    failure is contained to the desk it happened on."""
    inserted: dict[str, int] = {}
    for desk in desks.values():
        inserted[desk.id] = 0
        for repo in desk.repos:
            commits, problem = await asyncio.to_thread(read_repo, repo)
            try:
                if problem:
                    await _note_problem(desk.id, repo.name, problem)
                if commits:
                    rows = [{**c, "desk_id": desk.id, "repo": repo.name} for c in commits]
                    inserted[desk.id] += await store.add_commits(rows)
            except LedgerUnavailable:
                raise
            except Exception:
                logger.exception("desk collector: writing %s/%s failed (non-fatal)",
                                 desk.id, repo.name)
    return inserted
