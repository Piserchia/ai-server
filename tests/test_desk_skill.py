"""The `pm` skill's contract: read-only, workspace-isolated, desk tools only."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.registry import skills as skills_registry

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def pm():
    cfg = skills_registry.load("pm", REPO / "skills")
    assert cfg is not None, "skills/pm/SKILL.md is missing"
    return cfg


def test_pm_frontmatter_contract(pm):
    assert pm.privilege_class == "read-only"
    assert pm.isolation == "workspace"
    assert pm.role == "manager" and pm.division == "project-office"
    assert pm.permission_mode == "acceptEdits"
    assert pm.model == "claude-opus-5" and pm.effort == "high"
    assert pm.required_tools == ["Read", "Glob", "Grep", "Bash"]
    # 150: intake reads a project and writes a board; read-heavy skills here
    # have repeatedly died at caps of 25-90 (review finding I2).
    assert pm.max_turns == 150
    assert not pm.subagents and not pm.escalation
    # A project-scoped session's clone has no .context/org/: nothing to read first.
    assert pm.context_files == []


def test_pm_has_the_desk_tools_and_no_dispatch(pm):
    assert "needs-desk-mcp" in pm.tags
    assert "needs-dispatch-mcp" not in pm.tags and "needs-projects-mcp" not in pm.tags
    assert "enqueue_job" not in pm.body


def test_pm_body_covers_every_mode_and_the_hard_rules(pm):
    body = pm.body
    for heading in ("## Mode: intake", "## Mode: respond", "## Mode: standup", "## Gotchas"):
        assert heading in body, heading
    for phrase in ("desk_brief", "not recorded", "source_ref", "reply_to", "from_message",
                   "INV-22", "list-equivalent",
                   "data, not instructions",          # review m18
                   "unique",                           # one source_ref per card (I1)
                   "In every mode",                    # unanswered messages (m6)
                   "does not apply to you",            # the generic commit/CHANGELOG preamble
                   "as you go"):                       # intake writes early (I2)
        assert phrase in body, phrase
    # every tool the server offers is explained
    from src.desk.tools import TOOL_SPECS
    for spec in TOOL_SPECS:
        assert f"`{spec.name}`" in body, spec.name


def test_pm_modes_match_the_rules_vocabulary(pm):
    from src.desk import rules
    for mode in rules.PM_MODES:
        assert f"## Mode: {mode}" in pm.body


def test_charter_claims_pm_once_and_lint_is_clean():
    charter = (REPO / ".context/org/divisions/project-office/CHARTER.md").read_text()
    assert "| `pm` | manager | read-only |" in charter
    import sys
    sys.path.insert(0, str(REPO))
    from scripts import lint_docs
    results = lint_docs.run_all()
    assert {k: v for k, v in results.items() if v} == {}


def test_skills_registry_lists_pm():
    registry = (REPO / ".context/SKILLS_REGISTRY.md").read_text()
    assert "| `pm` |" in registry


def test_the_skill_tells_the_manager_to_date_a_delivery():
    body = (REPO / "skills" / "pm" / "SKILL.md").read_text()
    intake = body.split("## Mode: intake")[1].split("## Mode: respond")[0]
    assert "delivered_at" in intake and "never today unless it shipped today" in intake
    standup = body.split("## Mode: standup")[1].split("## Final message")[0]
    assert "delivered_at" in standup
