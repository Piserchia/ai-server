"""
Structural pins for the atlas supervisor skills that have lost runs to
`max_turns` (fast, no LLM, no DB).

`atlas-firm-rollup`: 11 of 16 runs between 2026-10-26 and 2026-12-01 ended
`terminal_reason=max_turns` at a cap of 25. The deterministic spine had landed
every time; the turns went to re-discovering `DATABASE_URL` (not exported into
the shell) and guessing `firm.checks` columns that do not exist. The skill now
reads one `firm.cli status` block instead of hand-rolled psql, and the atlas
repo keeps a byte-identical staging copy under `integrations/ai-server/`.

2026-12-04 — the same disease across the vertical: `atlas-advisors-ingest`
6/6 capped at 60, `atlas-quant-validate` 3/3 at 60, `atlas-value-research`
3/3 at 80, `atlas-quant-governor` 2/3 at 40, `alpha-governor` 9/69 at 50,
`atlas-build` 2/5 at 90. Every capped run had its deliverable written and
unpushed. The pins below hold each skill to "push the moment the artifact
exists" and to the deterministic helpers that replaced the discovery waste.

Run: SERVER_ROOT="$PWD" <venv>/bin/python -m pytest tests/test_atlas_skills.py -q
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ATLAS_STAGING = Path.home() / "Documents/repos/atlas/integrations/ai-server/skills"

_FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n(.*)\Z", re.DOTALL)


def _split(name: str) -> tuple[dict, str]:
    text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    m = _FRONTMATTER_RE.match(text)
    assert m, f"{name}: SKILL.md does not start with a `---` frontmatter block"
    return yaml.safe_load(m.group(1)), m.group(2)


def test_firm_rollup_turn_budget_fits_its_procedure():
    fm, _ = _split("atlas-firm-rollup")
    assert fm.get("max_turns", 0) >= 40, (
        f"atlas-firm-rollup max_turns={fm.get('max_turns')}: ok runs took 24–36 turns "
        f"and 11/16 died at 25"
    )


def test_firm_rollup_reads_status_instead_of_hand_rolled_psql():
    _, body = _split("atlas-firm-rollup")
    flat = re.sub(r"\s+", " ", body)
    i_spine = flat.find("firm.cli liveness")
    i_status = flat.find("-m firm.cli status")
    assert 0 < i_spine < i_status, (
        "atlas-firm-rollup: step 4 must be `firm.cli status`, after the three spine commands"
    )
    assert "$DATABASE_URL` is NOT exported" in flat, (
        "atlas-firm-rollup: the body must say the DB URL is not in the shell — every "
        "capped run lost turns to `psql \"$DATABASE_URL\"`"
    )
    assert "`outcome`/`value`/`limit_value`" in flat, (
        "atlas-firm-rollup: the body must name the firm.checks columns that do NOT exist"
    )


STAGED = ["atlas-firm-rollup", "atlas-advisors-ingest", "atlas-quant-validate",
          "atlas-quant-governor", "atlas-value-research", "atlas-build",
          "atlas-stock-decisions"]


@pytest.mark.parametrize("name", STAGED)
def test_staging_copy_is_identical(name):
    """The atlas repo stages these skills (SKILLS_REGISTRY: 'Staged from atlas
    integrations/ai-server/'); the two copies must not drift. 2026-12-04:
    the quant-validate GOTCHAS had forked for two months — the atlas copy
    held 170 lines of run lessons the job prompt never saw."""
    staged = ATLAS_STAGING / name
    if "Application Support" in str(ROOT):
        pytest.skip("dev-only: the deploy gate must not depend on a sibling repo's checkout")
    if not staged.is_dir():
        pytest.skip("atlas dev clone not present on this machine")
    for fn in ("SKILL.md", "GOTCHAS.md"):
        here, there = ROOT / "skills" / name / fn, staged / fn
        assert here.exists() == there.exists(), f"{name}/{fn} exists on one side only"
        if here.exists():
            assert here.read_bytes() == there.read_bytes(), (
                f"{name}/{fn} differs from the atlas staging copy"
            )


# ---------------------------------------------------------------- 2026-12-04

CAPS = {
    # skill: (minimum cap, why)
    "atlas-advisors-ingest": (120, "6/6 runs died at 60; ~55 calls with the CLI, 85 without"),
    "atlas-quant-validate": (90, "3/3 died at 60; spine ~17 calls, artifact push + optional code fix"),
    "atlas-quant-governor": (60, "2/3 died at 40; ~30 calls inside the five duties"),
    "atlas-value-research": (120, "3/3 died at 80; 12-01 committed at call 103 and died in the rebase"),
    "alpha-governor": (80, "9/69 died at 50 with the ledger entry written"),
    "atlas-build": (130, "ok runs reached num_turns 95–105 under a cap of 90"),
}


@pytest.mark.parametrize("name", sorted(CAPS))
def test_turn_budget_fits_its_procedure(name):
    fm, _ = _split(name)
    floor, why = CAPS[name]
    assert fm.get("max_turns", 0) >= floor, f"{name} max_turns={fm.get('max_turns')}: {why}"


def _flat(name: str) -> str:
    _, body = _split(name)
    return re.sub(r"\s+", " ", body)


def _ordered(flat: str, *needles: str) -> None:
    """Each needle must occur, and in this order."""
    pos = -1
    for n in needles:
        i = flat.find(n, pos + 1)
        assert i > pos, f"expected {n!r} after position {pos} — not found in order"
        pos = i


def test_advisors_ingest_runs_through_the_cli_and_pushes_per_persona():
    flat = _flat("atlas-advisors-ingest")
    _ordered(flat, "advisors.ingest_cli fetch", "advisors.ingest_cli pending",
             "advisors.ingest_cli commit-claims", "git push origin master",
             "record_run('ingest'")
    assert "extractions.jsonl" in flat, "the resume log must be named — it is what makes a capped run resumable"
    assert "Work ONE persona at a time: finish steps 4–6 for a persona before touching the next" in flat, (
        "without this the per-persona pull --rebase refuses on the next persona's modified files"
    )
    assert "python3.12 -m venv .venv && .venv/bin/pip install -q pyyaml yt-dlp pytest" in flat, (
        "bare python3 is 3.9 here (atlas-build GOTCHAS) and the package is never installed — "
        "`python -m advisors.ingest_cli` resolves from the advisors/ cwd"
    )
    assert "-e ." not in flat and "-e '.[dev]'" not in flat


CHAINED = ["atlas-advisors-ingest", "atlas-quant-validate", "atlas-quant-governor",
           "atlas-value-research", "alpha-governor"]
ONE_CALL_TAIL = "&& git pull --rebase origin master && git push origin master && git log --oneline -1`"
SECRETS_GUARD = "! git diff --cached -U0 | grep '^+' | grep -iE '(api[_-]?key|secret|password|token"


@pytest.mark.parametrize("name", CHAINED)
def test_commit_rebase_push_is_one_guarded_call(name):
    """The push is the deliverable: commit, rebase and push live in ONE Bash
    call (12-01 value-research committed and died in the rebase), guarded by
    a credential-SHAPED grep on added lines — the old `grep -qiE 'token|secret'`
    would have aborted the advisors push on 'the secret to investing'."""
    flat = _flat(name)
    i = flat.find(SECRETS_GUARD)
    assert i > 0, f"{name}: secrets guard must look for KEY=<16+ chars> on added lines, not bare words"
    j = flat.find(ONE_CALL_TAIL, i)
    assert j > i, f"{name}: the guarded `git commit` must be followed by rebase+push in the same call"
    assert "git commit -q" in flat[i:j], f"{name}: the commit must sit between the guard and the push"
    assert "rerun the chain" not in flat.lower().replace("never rerun the whole chain", ""), (
        f"{name}: a rejected push is recovered with pull --rebase + push — rerunning the chain "
        f"hits `git commit` with nothing staged"
    )
    assert "git pull --rebase origin master && git push origin master`" in flat, (
        f"{name}: the recovery command for a rejected push must be spelled out"
    )


def test_quant_validate_pushes_artifacts_before_redeploy_and_code():
    flat = _flat("atlas-quant-validate")
    _ordered(flat, "quantlab.cli sweep && .venv/bin/python -m quantlab.cli health",
             "Artifact commit + push", "git push origin master",
             "Surface the reports", "Code — only now")
    assert "FIRST, before any other work" in flat


def test_quant_governor_liveness_is_two_queries_and_commits_the_audit_first():
    flat = _flat("atlas-quant-governor")
    assert "terminal_reason, num_turns, created_at FROM jobs WHERE kind='atlas-quant-validate'" in flat
    assert "no `\\d`, no audit logs" in flat
    _ordered(flat, "## [A-####] AUDIT", "git add quant/evaluation/LEDGER.md CHANGELOG.md",
             "git push origin master")
    assert "Nothing else is written after the AUDIT entry exists until it has been pushed" in flat


def test_value_research_commit_rebase_push_is_one_call_and_ruff_is_not_a_gate():
    flat = _flat("atlas-value-research")
    assert "git commit -q -F" in flat and "&& git pull --rebase origin master && git push origin master" in flat
    assert "ruff is NOT a value gate" in flat
    assert "integrations/ai-server/skills/" in flat, "the staging copy must be on the never-edit list"


def test_alpha_governor_commits_the_ledger_before_housekeeping():
    flat = _flat("alpha-governor")
    _ordered(flat, "git add alpha-lab/evaluation/LEDGER.md", "git push origin master && git log",
             "Housekeeping (the `research/GOTCHAS.md` lesson, the `CHANGELOG.md` line) is a SECOND commit")
    assert "no `cron`, no `enabled`" in flat, "name the real schedules columns so the run stops `\\d`-ing"


def test_stock_decisions_is_read_only_digest():
    """atlas-stock-decisions (2026-12-13) reads the decision board and writes a
    digest. It must never persist the board (the atlas cron is the single
    writer), commit, or describe an order path."""
    fm, body = _split("atlas-stock-decisions")
    assert fm.get("isolation") == "workspace"
    assert "decision-board --json" in body
    assert "Never `--save`, never commit, never push." in body
    assert "never hand-roll psql" in body
