"""desk.yml: the roster of desks and the loader that validates it."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.config import settings
from src.desk import config as desk_config
from src.desk.config import DeskConfigError, desk_for_job, load_desks

REPO = Path(__file__).resolve().parent.parent

DESK_IDS = ["atlas", "sportsbetting", "moneymachine", "pickem",
            "baseball-bingo", "content-forge", "knowledge", "platform"]
PM_NAMES = ["Ledger", "Vig", "Penny", "Gus", "Dottie", "Quill", "Sage", "Alfred"]

_MINIMAL = """
desks:
  alpha:
    label: Alpha
    projects: [alpha]
    primary: alpha
    repos: [{name: alpha, paths: ["{projects_dir}/alpha"], fetch: false}]
    pm: {name: Ann, voice: plain}
    bench: [{name: Bea, voice: plain}]
"""


def _write(tmp_path, text: str) -> Path:
    """A roster in `tmp_path`, with the repository's skills beside it — the
    loader looks an ordered kind's skill up there, so these tests do not
    depend on where SERVER_ROOT points."""
    p = tmp_path / "desk.yml"
    p.write_text(text)
    if not (tmp_path / "skills").exists():
        (tmp_path / "skills").symlink_to(REPO / "skills", target_is_directory=True)
    return p


def _skill(tmp_path, name: str, frontmatter: str) -> None:
    folder = tmp_path / "skills" / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(f"---\n{frontmatter}---\n\nBody.\n")


def test_repo_file_loads_eight_desks():
    desks = load_desks(REPO / "desk.yml")
    assert list(desks) == DESK_IDS
    assert [d.pm.name for d in desks.values()] == PM_NAMES
    for d in desks.values():
        assert d.label and d.pm.voice and len(d.bench) == 2, d.id
        assert d.repos, d.id


def test_repo_file_desk_shapes():
    desks = load_desks(REPO / "desk.yml")
    assert desks["platform"].primary is None and desks["platform"].projects == ()
    assert desks["knowledge"].primary == "research"
    assert desks["knowledge"].projects == ("research", "research-deep", "ideas")
    assert {i for i, d in desks.items() if d.active} == {
        "atlas", "sportsbetting", "moneymachine", "platform"}


def test_seed_cards_present_on_platform():
    seed = load_desks(REPO / "desk.yml")["platform"].seed
    assert len(seed) == 3
    refs = {c.source_ref for c in seed}
    assert refs == {"spec-2026-12-02-project-desk#S4", "spec-2026-12-02-project-desk#S3",
                    "spec-2026-12-02-project-desk#5.11"}
    for card in seed:
        assert card.kind == "owner_action" and card.why and card.steps and card.effort
    access = next(c for c in seed if c.source_ref.endswith("#S4"))
    assert access.severity == "high"


def test_placeholders_expand(tmp_path):
    desks = load_desks(_write(tmp_path, _MINIMAL))
    assert desks["alpha"].repos[0].paths == (str(settings.projects_dir / "alpha"),)
    platform = load_desks(REPO / "desk.yml")["platform"]
    assert platform.repos[0].paths[0] == str(settings.server_root)


def test_home_dir_paths_expand():
    atlas = load_desks(REPO / "desk.yml")["atlas"]
    assert atlas.repos[0].paths[0] == str(settings.projects_dir / "atlas")
    assert atlas.repos[0].paths[1] == str(Path.home() / "Documents" / "repos" / "atlas")


def test_duplicate_project_rejected(tmp_path):
    text = _MINIMAL + """
  beta:
    label: Beta
    projects: [alpha]
    primary: alpha
    repos: [{name: beta, paths: ["{projects_dir}/alpha"], fetch: false}]
    pm: {name: Cy, voice: plain}
    bench: []
"""
    with pytest.raises(DeskConfigError, match="alpha.*more than one desk"):
        load_desks(_write(tmp_path, text))


def test_primary_must_be_listed(tmp_path):
    with pytest.raises(DeskConfigError, match="alpha.*primary"):
        load_desks(_write(tmp_path, _MINIMAL.replace("primary: alpha", "primary: other")))


def test_bad_id_rejected(tmp_path):
    with pytest.raises(DeskConfigError, match="Bad_Id"):
        load_desks(_write(tmp_path, _MINIMAL.replace("  alpha:\n", "  Bad_Id:\n", 1)))


def test_duplicate_pm_name_rejected(tmp_path):
    with pytest.raises(DeskConfigError, match="Ann"):
        load_desks(_write(tmp_path, _MINIMAL.replace("name: Bea", "name: Ann")))


def test_bad_seed_severity_rejected(tmp_path):
    text = _MINIMAL + """    seed:
      - {kind: owner_action, title: T, why: W, unblocks: U, steps: [s], effort: 1 min,
         severity: urgent, source_ref: x#1}
"""
    with pytest.raises(DeskConfigError, match="severity"):
        load_desks(_write(tmp_path, text))


def test_missing_file_is_a_config_error(tmp_path):
    with pytest.raises(DeskConfigError, match="not found"):
        load_desks(tmp_path / "nope.yml")


def test_get_desk_unknown_id():
    with pytest.raises(DeskConfigError, match="no desk"):
        desk_config.get_desk("nope", REPO / "desk.yml")


@pytest.mark.parametrize("kind, slug, expected", [
    ("atlas-build", None, "atlas"),
    ("alpha-governor", None, "atlas"),
    ("mm-ceo", None, "moneymachine"),
    ("task", "pickem", "pickem"),
    ("research-report", None, "knowledge"),
    ("task", "research-deep", "knowledge"),
    ("server-upkeep", None, "platform"),
    ("knowledge-manager", None, "platform"),
    ("chat", None, "platform"),          # spec §5.2: "... else to `platform`"
    (None, None, "platform"),
    ("atlas-build", "pickem", "pickem"),  # the project slug wins over the prefix
    ("pm", None, "platform"),
])
def test_desk_for_job(kind, slug, expected):
    desks = load_desks(REPO / "desk.yml")
    assert desk_for_job(kind, slug, desks) == expected


def test_settings_defaults():
    # The DECLARED defaults, not the live values: the deploy gate runs with
    # production's .env exported, where the owner may have flipped the kill
    # switch or changed the budget.
    from src.config import Settings
    fields = Settings.model_fields
    assert fields["desk_enabled"].default is True
    assert fields["desk_weekly_budget_usd"].default == 40.0
    assert fields["desk_system_wakes_per_day"].default == 6
    assert fields["desk_alerts_enabled"].default is True
    assert fields["desk_public_url"].default == ""
    assert fields["desk_orders_enabled"].default is True
    assert fields["desk_orders_per_request"].default == 6
    assert fields["desk_worker_jobs_per_day"].default == 8
    assert fields["desk_request_pause_usd"].default == 25.0
    assert fields["desk_owner_wakes_per_day"].default == 30


def test_the_production_checkout_is_never_fetched_by_the_collector():
    # Review finding m16: `{server_root}` is the live production checkout; the
    # deploy path owns its refs. Project clones are fetched; this one is read.
    desks = load_desks(REPO / "desk.yml")
    assert [r.fetch for r in desks["platform"].repos] == [False]
    assert all(r.fetch for r in desks["atlas"].repos)


# ── what a desk may order (phase 2) ─────────────────────────────────────────

_ORDERS = """    orders:
      kinds: [pm-worker, deploy-director]
      deploy: alpha
      approval: owner
"""


def test_orders_block_parses(tmp_path):
    desk = load_desks(_write(tmp_path, _MINIMAL + _ORDERS))["alpha"]
    assert desk.order_kinds == ("pm-worker", "deploy-director")
    assert desk.deploy_target == "alpha" and desk.deploy_approval == "owner"


def test_orders_default_is_the_plain_worker_for_a_desk_with_a_project(tmp_path):
    desk = load_desks(_write(tmp_path, _MINIMAL))["alpha"]
    assert desk.order_kinds == ("pm-worker",) and desk.deploy_target is None
    assert desk.deploy_approval == "manifest"
    no_project = _MINIMAL.replace("projects: [alpha]", "projects: []").replace(
        "primary: alpha", "primary: null")
    assert load_desks(_write(tmp_path, no_project))["alpha"].order_kinds == ()
    empty = load_desks(_write(tmp_path, _MINIMAL + "    orders: {kinds: []}\n"))["alpha"]
    assert empty.order_kinds == ()            # an explicit empty list means none


@pytest.mark.parametrize("block, message", [
    ("    orders: {kinds: [pm-worker], color: red}\n", "alpha.*orders.*color"),
    ("    orders: {kinds: [pm-worker, god]}\n", "alpha.*god.*may not be ordered"),
    ("    orders: {kinds: [pm-worker, mm-execute]}\n", "alpha.*mm-execute.*may not be ordered"),
    ("    orders: {kinds: [atlas-redeploy]}\n", "alpha.*atlas-redeploy.*may not be ordered"),
    ("    orders: {kinds: [pm-worker, deploy-director]}\n", "alpha.*deploy-director.*deploy"),
    ("    orders: {kinds: [pm-worker], deploy: alpha}\n", "alpha.*deploy.*deploy-director"),
    ("    orders: {kinds: pm-worker}\n", "alpha.*kinds.*list"),
    # Review F2: a skill that runs with no clone and no guard hooks must not be
    # startable from a manager's free-text brief.
    ("    orders: {kinds: [pm-worker, research-report]}\n", "alpha.*research-report.*isolat"),
    ("    orders: {kinds: [pm-worker, research-deep]}\n", "alpha.*research-deep.*isolat"),
    ("    orders: {kinds: [pm-worker, no-such-skill]}\n", "alpha.*no-such-skill.*no skill"),
    ("    orders: {kinds: [pm-worker, deploy-director], deploy: alpha, approval: sometimes}\n",
     "alpha.*approval"),
    ("    orders: [pm-worker]\n", "alpha.*orders.*mapping"),
])
def test_orders_block_errors(tmp_path, block, message):
    with pytest.raises(DeskConfigError, match=message):
        load_desks(_write(tmp_path, _MINIMAL + block))


def test_repo_file_order_lists():
    from src.desk import orders
    desks = load_desks(REPO / "desk.yml")
    for slug in ("atlas", "sportsbetting", "moneymachine", "pickem", "baseball-bingo",
                 "content-forge"):
        assert desks[slug].order_kinds == ("pm-worker", "deploy-director"), slug
        assert desks[slug].deploy_target == slug
    assert desks["knowledge"].order_kinds == ("pm-worker",)
    assert desks["knowledge"].deploy_target is None
    # Review F5: the rule that a deploy needs the owner is kept HERE, outside
    # the project, for the one project whose manifest says so today.
    assert desks["content-forge"].deploy_approval == "owner"
    assert desks["sportsbetting"].deploy_approval == "manifest"
    # the server itself is ordered through platform kinds, which arrive in milestone 2
    assert desks["platform"].order_kinds == () and desks["platform"].deploy_target is None
    assert not [k for d in desks.values() for k in d.order_kinds if orders.is_forbidden_kind(k)]


# ── second review of milestone 1 ────────────────────────────────────────────


def test_the_tests_above_do_not_depend_on_the_servers_skills(tmp_path, monkeypatch):
    # They failed in a checkout whose SERVER_ROOT points at a tree without the
    # new skills (the dev checkout's .env points at production).
    from src.config import settings
    monkeypatch.setattr(settings, "server_root", tmp_path / "nowhere")
    desk = load_desks(_write(tmp_path, _MINIMAL + _ORDERS))["alpha"]
    assert desk.order_kinds == ("pm-worker", "deploy-director")


def test_a_desk_with_no_orders_block_gets_the_same_isolation_check(tmp_path):
    # The default kind was handed out unchecked.
    _skill(tmp_path, "pm-worker", "name: pm-worker\ndescription: x\nisolation: none\n")
    with pytest.raises(DeskConfigError, match="alpha.*pm-worker.*isolat"):
        load_desks(_write(tmp_path, _MINIMAL))


def test_a_skill_file_that_cannot_be_read_is_a_config_error_in_a_sentence(tmp_path):
    # It used to escape as the registry's own exception: every Desk route
    # answered a bare 500 instead of "desk.yml cannot be used: …".
    folder = tmp_path / "skills" / "pm-worker"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: [unclosed\n---\nBody.\n")
    with pytest.raises(DeskConfigError, match="alpha.*pm-worker.*cannot be read"):
        load_desks(_write(tmp_path, _MINIMAL + _ORDERS))
