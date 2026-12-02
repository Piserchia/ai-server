"""
Structural pins for the atlas supervisor skills that have lost runs to
`max_turns` (fast, no LLM, no DB).

`atlas-firm-rollup`: 11 of 16 runs between 2026-10-26 and 2026-12-01 ended
`terminal_reason=max_turns` at a cap of 25. The deterministic spine had landed
every time; the turns went to re-discovering `DATABASE_URL` (not exported into
the shell) and guessing `firm.checks` columns that do not exist. The skill now
reads one `firm.cli status` block instead of hand-rolled psql, and the atlas
repo keeps a byte-identical staging copy under `integrations/ai-server/`.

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


def test_firm_rollup_staging_copy_is_identical():
    """The atlas repo stages this skill (SKILLS_REGISTRY: 'Staged from atlas
    integrations/ai-server/'); the two copies must not drift."""
    staged = ATLAS_STAGING / "atlas-firm-rollup"
    if "Application Support" in str(ROOT):
        pytest.skip("dev-only: the deploy gate must not depend on a sibling repo's checkout")
    if not staged.is_dir():
        pytest.skip("atlas dev clone not present on this machine")
    for fn in ("SKILL.md", "GOTCHAS.md"):
        here = (ROOT / "skills/atlas-firm-rollup" / fn).read_bytes()
        there = (staged / fn).read_bytes()
        assert here == there, f"atlas-firm-rollup/{fn} differs from the atlas staging copy"
