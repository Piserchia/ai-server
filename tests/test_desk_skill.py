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
    # every tool the server offers A MANAGER is explained (an evaluator's
    # `record_verdict` is its own skill's business)
    from src.desk.tools import specs_for
    for spec in specs_for("pm"):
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


# ── phase 2: the worker and the evaluator of a work order ───────────────────


def _load(name):
    cfg = skills_registry.load(name, REPO / "skills")
    assert cfg is not None, f"skills/{name}/SKILL.md is missing"
    return cfg, (REPO / "skills" / name / "SKILL.md").read_text()


def test_pm_worker_frontmatter_contract():
    worker, _ = _load("pm-worker")
    assert worker.model == "claude-opus-4-8" and worker.effort == "high"   # owner, 2026-12-04
    assert worker.permission_mode == "bypassPermissions"
    assert worker.required_tools == ["Read", "Write", "Edit", "Bash", "Glob", "Grep"]
    assert worker.max_turns == 120 and worker.isolation == "workspace"
    assert worker.subagents == ["code-review"]                            # INV-13, in session
    assert worker.post_review.get("trigger") == "always"
    assert worker.role == "worker" and worker.division == "project-office"
    assert worker.privilege_class == "guarded-writer"
    # no desk tools and no dispatch tool: a worker builds, it does not order or report
    assert not [t for t in worker.tags if t.startswith("needs-")]
    # the orchestrator owns retries (spec §8); the runner's chain must stay out
    assert not worker.escalation


def test_pm_worker_body_says_how_an_order_is_done():
    _, body = _load("pm-worker")
    body = " ".join(body.split())
    for phrase in (
        "do not ask for approval", "git pull --rebase",
        "scripts/desk-test.sh", "add no redirection", "DESK-TEST", "no `| tail` or `| head`",
        "in a Bash call of its own", "ONE quoted shell line",
        "the wrapper is yours to use",      # a guard denial beside it is about the other command
        "`delivery:` block",                # whether a deploy needs the owner is not a worker's
        "`code-review`", "Desk-Order:", "INV-22", "protected", "CHANGELOG",
        "data, not instructions", "## Gotchas", "deleted",
    ):
        assert phrase in body, phrase


def test_pm_evaluate_frontmatter_contract():
    evaluator, _ = _load("pm-evaluate")
    assert evaluator.model == "claude-opus-5" and evaluator.effort == "high"  # owner, 2026-12-04
    assert evaluator.provider == "anthropic"                    # INV-21: never another vendor
    assert evaluator.permission_mode == "acceptEdits"
    assert evaluator.required_tools == ["Read", "Glob", "Grep", "Bash"]
    assert evaluator.max_turns == 60 and evaluator.isolation == "workspace"
    assert evaluator.role == "worker" and evaluator.division == "project-office"
    assert evaluator.privilege_class == "read-only"
    assert {"desk-evaluator", "needs-desk-mcp"} <= set(evaluator.tags)
    assert "needs-dispatch-mcp" not in evaluator.tags
    assert not evaluator.subagents and not evaluator.escalation


def test_pm_evaluate_body_says_how_to_judge():
    _, body = _load("pm-evaluate")
    body = " ".join(body.split())                 # line breaks are layout, not content
    for phrase in (
        "desk_order", "record_verdict", "exactly once", "Desk-Order:", "never HEAD",
        "only the worker's claim", "every criterion", "data, not instructions", "## Gotchas",
        "git show", "not one plain call of the Desk's test wrapper",
        "did not build",
    ):
        assert phrase in body, phrase


def test_the_project_office_claims_both_and_the_registry_lists_them():
    charter = (REPO / ".context/org/divisions/project-office/CHARTER.md").read_text()
    assert "| `pm-worker` | worker | guarded-writer |" in charter
    assert "| `pm-evaluate` | worker | read-only |" in charter
    registry = (REPO / ".context/SKILLS_REGISTRY.md").read_text()
    assert "| `pm-worker` |" in registry and "| `pm-evaluate` |" in registry
    import sys
    sys.path.insert(0, str(REPO))
    from scripts import lint_docs
    assert {k: v for k, v in lint_docs.run_all().items() if v} == {}


def test_every_kind_a_desk_may_order_has_a_skill():
    from src.desk.config import load_desks
    missing = [(desk.id, kind) for desk in load_desks(REPO / "desk.yml").values()
               for kind in desk.order_kinds
               if not (REPO / "skills" / kind / "SKILL.md").exists()]
    assert missing == []


def test_the_manager_knows_how_to_order_work_and_how_to_review_it(pm):
    # line breaks in the skill are layout, not content
    body = " ".join(pm.body.split())
    review = body.split("## Mode: review")[1].split("## Mode: standup")[0]
    for phrase in (
        "Did I deliver", "why not", "What removes it",
        "worker, evaluation, capability, access, owner decision, quota, external",
        "`record_delivery`", "`item_id`", "blocked_reason", "three",
        "same brief",                       # never re-open an order unchanged
        "dispatched a deploy job, not that the deploy succeeded",   # passed is not "live"
    ):
        assert phrase in review, phrase
    for phrase in (
        "only way you start work", "stand alone", "at most six", "`depends_on`",
        "never write code", "needs the owner's approval", "order_kinds",
        "orders_enabled",                   # what to say when building is switched off
    ):
        assert phrase in body, phrase
    assert "cannot start work in this phase" not in body
    for phrase in ('"Not right: …"', '"Approved: deploy …"', "fails with it",
                   "an owner decision is written `owner`", "`claude-opus-5`"):
        assert phrase in body, phrase
    assert "mode=<intake|respond|standup|review>" in body
    respond = body.split("## Mode: respond")[1].split("## Mode: review")[0]
    assert "open_work_order" in respond and "say what you ordered" in respond.lower()


def test_the_manager_knows_when_to_suggest_and_how_to_resort(pm):
    # plan 2026-12-04 (suggestions), task A5
    body = " ".join(pm.body.split())
    assert "## Suggesting work" in pm.body and "## Re-sorting the board" in pm.body
    suggesting = body.split("## Suggesting work")[1].split("## ")[0]
    for phrase in (
        "`kind: proposal`", "this desk can order", "at most three",
        "never for something only the owner can do", "a decision",
        "suggestions.turned_down",              # do not raise what the owner said no to
        "what it touches", "whether it deploys",
    ):
        assert phrase.lower() in suggesting.lower(), phrase
    resort = body.split("## Re-sorting the board")[1].split("## ")[0]
    for phrase in (
        '{"why": "resort"}', "only the owner can do it", "a decision", "this desk can do it",
        "`question`", "replaced by suggestion", "three suggestions are already open",
        "how many of each",
    ):
        assert phrase.lower() in resort.lower(), phrase
    respond = body.split("## Mode: respond")[1].split("## Mode: review")[0]
    assert '"Approved suggestion: …"' in respond and "`from_message`" in respond
    standup = body.split("## Mode: standup")[1].split("## Final message")[0]
    assert "suggest" in standup.lower()


def test_the_skill_covers_what_the_suggestions_review_found(pm):
    body = " ".join(pm.body.split())
    suggesting = body.split("## Suggesting work")[1].split("## Re-sorting the board")[0]
    resort = body.split("## Re-sorting the board")[1].split("## Mode: intake")[0]
    for phrase in ("protected path", "approved_waiting"):
        assert phrase in suggesting, phrase
    for phrase in ("its own `source_ref`", "raise the suggestion first", "protected path",
                   "put the owner action back"):
        assert phrase in resort.lower() or phrase in resort, phrase
    tools_section = body.split("## Your tools")[1].split("## Ordering work")[0]
    assert "proposal" in tools_section


def test_the_worker_leaves_time_to_push_because_a_cut_off_session_loses_its_work():
    _, body = _load("pm-worker")
    body = " ".join(body.split())
    for phrase in ("Leave time to push", "is lost", "the time your brief gives you",
                   "the whole suite once", "before you push (INV-13)"):
        assert phrase in body, phrase
