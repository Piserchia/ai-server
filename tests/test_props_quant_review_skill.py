"""The `props-quant-review` skill's contract: read-only, and its half of the
two-repo contract with the sportsbetting promotion path pinned verbatim.

The project side (its verdict parser and the fixture of the same two worked
examples) lives in the sportsbetting repo; the plan's "Shared contract"
section is the single source of the exact text on both sides.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.registry import skills as skills_registry

# The worktree's own skills dir: the dev .env points SERVER_ROOT at production.
REPO = Path(__file__).resolve().parent.parent

DESCRIPTION_FORMS = ("props-quant-review candidate=<id>", "props-quant-review monthly=<YYYY-MM>")
SCHEMAS = ('{"verdict": "approve"|"veto", "confidence": "low"|"medium"|"high", "reasons": [str, ...]}',
           '{"verdict": "ok"|"concern"|"recommend_revert", "summary": str, "findings": [str, ...]}')
PACK_PATHS = ("volumes/sportsbetting/promotions/<id>/evidence/",
              "volumes/sportsbetting/promotions/monthly-<YYYY-MM>/evidence/")
EXAMPLES = (
    """Candidate serving-20261205-063012: switch the card from the legacy model to v2.
The gate passed on 2026-12-04 and 2026-12-05 with 9 evaluation slates.
Brier versus the market passes by 0.0004, inside the 0.0006 day-to-day change between the two reports.
Slate 2026-11-28 carries most of the improvement; without it the clause would fail.
No critical monitor finding is open.
Veto: the margin is inside the noise and one slate carries it.

```json
{"verdict": "veto", "confidence": "medium", "reasons": ["Brier versus the market passes by 0.0004, inside the 0.0006 day-to-day change", "One slate (2026-11-28) carries most of the improvement"]}
```""",
    """Monthly review 2026-12: the legacy model served all month; the v2 gate ran 28 times and passed twice.
Price versus close is inconclusive (n 212 over 14 slates); calibration is within tolerance.
No promotion opened; no veto or revert this month.

```json
{"verdict": "ok", "summary": "Legacy served all month with no open critical finding; the v2 gate passed 2 of 28 runs.", "findings": ["Price versus close is inconclusive over 14 slates", "The gate's coverage clause failed on 26 of 28 runs"]}
```""",
)   # S-M9: full text, fences included


@pytest.fixture
def cfg():
    loaded = skills_registry.load("props-quant-review", REPO / "skills")
    assert loaded is not None, "skills/props-quant-review/SKILL.md is missing"
    return loaded


def test_frontmatter_contract(cfg):
    assert (cfg.model, cfg.effort, cfg.max_turns, cfg.isolation) == ("claude-opus-5", "high", 40, "none")
    assert cfg.required_tools == ["Read", "Glob", "Grep"] and cfg.permission_mode == "acceptEdits"
    assert (cfg.role, cfg.division, cfg.privilege_class) == ("worker", "delivery", "read-only")
    assert cfg.tags == ["sportsbetting", "review"] and not cfg.subagents and not cfg.escalation


def test_body_states_the_two_repo_contract_verbatim(cfg):
    for text in DESCRIPTION_FORMS + SCHEMAS + PACK_PATHS + EXAMPLES:
        assert text in cfg.body, text
    assert "## Gotchas" in cfg.body and "does not apply to you" in cfg.body   # ruling H


# Final review I3: the runner's "Task events" paragraph (src/runner/session.py) asks every
# non-chat session to end with TASK_COMPLETE; a line after the fence is no verdict (ruling C).
NO_MARKER = ("Write no `TASK_COMPLETE:`, `TASK_QUESTION:` or any other marker line: the\n"
             "runner's task-events paragraph does not apply to you. The json block is the\n"
             "last thing you write.")
# Task 7 ruling (2026-12-04 21:12): any of the three drill markers; a DRILL first line.
DRILL_MARKERS = ("`drill-`", '`"change_kind": "drill"`', '`index.json` has `"drill": true`')
DRILL_FIRST_LINE = "`DRILL (nothing will change): `"


def _section(body: str, heading: str) -> str:
    start = body.index(heading)
    end = body.find("\n## ", start + len(heading))
    return body[start:end if end != -1 else len(body)]


def test_final_message_forbids_runner_markers(cfg):
    final = _section(cfg.body, "## Final message")
    assert NO_MARKER in final
    gotchas = _section(cfg.body, "## Gotchas")
    for text in ("`TASK_COMPLETE:`", "`TASK_QUESTION:`", "The json block is the\n  last thing you write."):
        assert text in gotchas, text


def test_drill_markers_and_first_line(cfg):
    veto = _section(cfg.body, "## Veto rules")
    for text in DRILL_MARKERS + (DRILL_FIRST_LINE,):
        assert text in veto, text
    assert "`candidate.json` `drill: true`" not in cfg.body
    gotchas = _section(cfg.body, "## Gotchas")
    assert "`DRILL (nothing will change): `" in gotchas and '`"change_kind": "drill"`' in gotchas


def test_no_write_or_dispatch_path(cfg):
    assert not {"Bash", "Write", "Edit"} & set(cfg.required_tools)
    assert "needs-dispatch-mcp" not in cfg.tags and "enqueue_job" not in cfg.body
