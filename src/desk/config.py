"""
Load and validate the repo-root `desk.yml`: the roster of desks.

A desk is the unit the owner sees in the Desk app: one project manager, one
board, one chat. A desk id is NOT a project slug — a desk covers one or more
hosted projects (`knowledge` covers three) or none (`platform` is the server
repo itself). Everything static about a desk lives in the file: which
projects and repos it covers, which skill-name prefixes belong to it, which
documents its PM reads first, the PM's name and voice, and the cards seeded
at launch.

Mutable state (who the PM is today, cards, messages) is in Postgres
(`desk_*`), never here: production is pull-only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import yaml

from src.config import settings
from src.desk import orders
from src.registry import skills as skills_registry

DESK_FILE_NAME = "desk.yml"
DEFAULT_DESK = "platform"          # spec §5.2: a job that matches no desk belongs here
_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
_SEVERITIES = ("low", "normal", "high")


class DeskConfigError(ValueError):
    """`desk.yml` is missing, unreadable or breaks a rule. The message names
    the desk and the field."""


@dataclass(frozen=True)
class RepoSpec:
    name: str
    paths: tuple[str, ...]      # candidates, first readable git checkout wins
    fetch: bool                 # run `git fetch` before reading the log


@dataclass(frozen=True)
class Persona:
    name: str
    voice: str


@dataclass(frozen=True)
class SeedCard:
    kind: str
    title: str
    why: str
    unblocks: str
    steps: tuple[str, ...]
    effort: str
    severity: str
    source_ref: str


@dataclass(frozen=True)
class DeskSpec:
    id: str
    label: str
    projects: tuple[str, ...]
    primary: str | None
    repos: tuple[RepoSpec, ...]
    skill_prefixes: tuple[str, ...]
    sources: tuple[str, ...]
    pm: Persona
    bench: tuple[Persona, ...]
    seed: tuple[SeedCard, ...]
    active: bool
    order_kinds: tuple[str, ...] = ()      # what this desk's manager may order (spec §5.6)
    deploy_target: str | None = None       # what `deploy-director` is told; None = no deploys
    # "owner": a deploy always needs the owner's Approve, whatever the project's
    # own manifest says (a worker can edit that file). "manifest": follow it.
    deploy_approval: str = "manifest"


# ── Parsing ─────────────────────────────────────────────────────────────────


def default_path() -> Path:
    return settings.server_root / DESK_FILE_NAME


def _expand(path: str) -> str:
    out = path.replace("{server_root}", str(settings.server_root))
    out = out.replace("{projects_dir}", str(settings.projects_dir))
    return str(Path(out).expanduser())


def _strs(value: Any, desk_id: str, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise DeskConfigError(f"desk `{desk_id}`: `{field}` must be a list of strings")
    return tuple(v.strip() for v in value if v.strip())


_ORDER_KEYS = frozenset({"kinds", "deploy", "approval"})
_DEPLOY_KIND = "deploy-director"
_APPROVALS = ("manifest", "owner")


def _check_kinds(kinds: tuple[str, ...], desk_id: str, skills_dir: Path | None) -> None:
    """Refuse a kind that may never be ordered, has no skill, has a skill file
    that cannot be read, or does not run in an isolated clone."""
    for kind in kinds:
        if orders.is_forbidden_kind(kind):
            raise DeskConfigError(f"desk `{desk_id}`: `{kind}` may not be ordered from the Desk")
        if kind in orders.NO_EVALUATOR_KINDS:
            continue                    # the deploy director: read-only, runs no brief
        try:
            skill = skills_registry.load(kind, skills_dir)
        except skills_registry.SkillFrontmatterError as exc:
            # Kept a DeskConfigError so every Desk surface can say it in a
            # sentence instead of answering a bare 500.
            raise DeskConfigError(
                f"desk `{desk_id}`: the skill file of `{kind}` cannot be read: {exc}") from exc
        if skill is None:
            raise DeskConfigError(f"desk `{desk_id}`: `{kind}` is listed but there is no skill "
                                  f"of that name")
        if skill.isolation != "workspace":
            raise DeskConfigError(
                f"desk `{desk_id}`: `{kind}` cannot be ordered: it does not run in an isolated "
                f"clone (isolation: {skill.isolation or 'none'})")


def _orders(value: Any, desk_id: str, has_project: bool,
            skills_dir: Path | None = None) -> tuple[tuple[str, ...], str | None, str]:
    """A desk's `orders:` block → (kinds, deploy target, deploy approval). No
    block means the plain worker for a desk that has a project and nothing
    for one that does not (the server itself is ordered through platform
    kinds). Refused here, at load, whatever a board says: a kind that may
    never be ordered, and a kind whose skill does not run in an isolated
    clone — a manager's free-text brief must never start a session with no
    clone and no guard hooks."""
    if value is None:
        kinds = (orders.DEFAULT_KIND,) if has_project else ()
        _check_kinds(kinds, desk_id, skills_dir)     # the default is checked like any other
        return kinds, None, "manifest"
    if not isinstance(value, dict):
        raise DeskConfigError(f"desk `{desk_id}`: `orders` must be a mapping")
    unknown = sorted(set(value) - _ORDER_KEYS)
    if unknown:
        raise DeskConfigError(f"desk `{desk_id}`: `orders` has unknown key(s) {unknown}")
    raw_kinds = value.get("kinds")
    if raw_kinds is not None and not isinstance(raw_kinds, list):
        raise DeskConfigError(f"desk `{desk_id}`: `orders.kinds` must be a list of skill names")
    kinds = tuple(orders.normalize_kind(k) for k in _strs(raw_kinds, desk_id, "orders.kinds"))
    _check_kinds(kinds, desk_id, skills_dir)
    approval = str(value.get("approval") or "manifest").strip()
    if approval not in _APPROVALS:
        raise DeskConfigError(
            f"desk `{desk_id}`: `orders.approval` must be one of {', '.join(_APPROVALS)}")
    deploy = str(value.get("deploy") or "").strip() or None
    if _DEPLOY_KIND in kinds and deploy is None:
        raise DeskConfigError(
            f"desk `{desk_id}`: `{_DEPLOY_KIND}` is listed but `orders.deploy` does not say "
            f"what it deploys")
    if deploy is not None and _DEPLOY_KIND not in kinds:
        raise DeskConfigError(
            f"desk `{desk_id}`: `orders.deploy` is set but `{_DEPLOY_KIND}` is not in its kinds")
    return kinds, deploy, approval


def _persona(value: Any, desk_id: str, field: str) -> Persona:
    if not isinstance(value, dict) or not str(value.get("name") or "").strip():
        raise DeskConfigError(f"desk `{desk_id}`: `{field}` needs a name")
    voice = str(value.get("voice") or "").strip()
    if not voice:
        raise DeskConfigError(f"desk `{desk_id}`: `{field}` needs a voice")
    return Persona(name=str(value["name"]).strip(), voice=voice)


def _repo(value: Any, desk_id: str) -> RepoSpec:
    if not isinstance(value, dict) or not str(value.get("name") or "").strip():
        raise DeskConfigError(f"desk `{desk_id}`: every repo needs a name")
    paths = _strs(value.get("paths"), desk_id, "repos.paths")
    if not paths:
        raise DeskConfigError(f"desk `{desk_id}`: repo `{value['name']}` needs at least one path")
    return RepoSpec(name=str(value["name"]).strip(),
                    paths=tuple(_expand(p) for p in paths),
                    fetch=bool(value.get("fetch", False)))


def _seed(value: Any, desk_id: str) -> SeedCard:
    if not isinstance(value, dict):
        raise DeskConfigError(f"desk `{desk_id}`: a seed card must be a mapping")
    title = str(value.get("title") or "").strip()
    kind = str(value.get("kind") or "").strip()
    severity = str(value.get("severity") or "normal").strip()
    if kind != "owner_action":
        raise DeskConfigError(
            f"desk `{desk_id}`: seed card `{title}` has kind `{kind}`; only `owner_action` is seeded")
    if severity not in _SEVERITIES:
        raise DeskConfigError(
            f"desk `{desk_id}`: seed card `{title}` has severity `{severity}`, "
            f"not one of {list(_SEVERITIES)}")
    card = SeedCard(
        kind=kind, title=title,
        why=str(value.get("why") or "").strip(),
        unblocks=str(value.get("unblocks") or "").strip(),
        steps=_strs(value.get("steps"), desk_id, "seed.steps"),
        effort=str(value.get("effort") or "").strip(),
        severity=severity,
        source_ref=str(value.get("source_ref") or "").strip(),
    )
    for field in ("title", "why", "effort", "source_ref"):
        if not getattr(card, field):
            raise DeskConfigError(f"desk `{desk_id}`: seed card `{title}` is missing `{field}`")
    if not card.steps:
        raise DeskConfigError(f"desk `{desk_id}`: seed card `{title}` needs steps")
    return card


def parse_desks(raw: Any, skills_dir: Path | None = None) -> dict[str, DeskSpec]:
    """Turn the parsed YAML into validated specs, in file order. `skills_dir`
    is where an ordered kind's skill is looked up (default: the server's)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("desks"), dict) or not raw["desks"]:
        raise DeskConfigError("desk.yml needs a non-empty `desks:` mapping")
    desks: dict[str, DeskSpec] = {}
    project_owner: dict[str, str] = {}
    names: dict[str, str] = {}
    for desk_id, body in raw["desks"].items():
        desk_id = str(desk_id)
        if not _ID_RE.match(desk_id):
            raise DeskConfigError(
                f"desk id `{desk_id}` must be lowercase letters, digits and dashes (2-32 chars)")
        if not isinstance(body, dict):
            raise DeskConfigError(f"desk `{desk_id}` must be a mapping")
        projects = _strs(body.get("projects"), desk_id, "projects")
        primary = body.get("primary")
        primary = str(primary).strip() if primary else None
        if primary is not None and primary not in projects:
            raise DeskConfigError(
                f"desk `{desk_id}`: primary `{primary}` is not in its projects {list(projects)}")
        for slug in projects:
            if slug in project_owner:
                raise DeskConfigError(
                    f"project `{slug}` is listed under more than one desk "
                    f"(`{project_owner[slug]}` and `{desk_id}`)")
            project_owner[slug] = desk_id
        pm = _persona(body.get("pm"), desk_id, "pm")
        bench = tuple(_persona(b, desk_id, "bench") for b in (body.get("bench") or []))
        for persona in (pm, *bench):
            if persona.name in names:
                raise DeskConfigError(
                    f"PM name `{persona.name}` is used twice "
                    f"(`{names[persona.name]}` and `{desk_id}`)")
            names[persona.name] = desk_id
        repos = tuple(_repo(r, desk_id) for r in (body.get("repos") or []))
        if not repos:
            raise DeskConfigError(f"desk `{desk_id}` needs at least one repo")
        order_kinds, deploy_target, deploy_approval = _orders(
            body.get("orders"), desk_id, primary is not None, skills_dir)
        desks[desk_id] = DeskSpec(
            id=desk_id,
            label=str(body.get("label") or desk_id).strip(),
            projects=projects,
            primary=primary,
            repos=repos,
            skill_prefixes=_strs(body.get("skill_prefixes"), desk_id, "skill_prefixes"),
            sources=_strs(body.get("sources"), desk_id, "sources"),
            pm=pm,
            bench=bench,
            seed=tuple(_seed(c, desk_id) for c in (body.get("seed") or [])),
            active=bool(body.get("active", False)),
            order_kinds=order_kinds,
            deploy_target=deploy_target,
            deploy_approval=deploy_approval,
        )
    return desks


_cache: dict[tuple[str, float], dict[str, DeskSpec]] = {}


def load_desks(path: Path | None = None) -> dict[str, DeskSpec]:
    """The desks in file order. Cached per (path, mtime), so an edit is picked
    up without a restart and an unchanged file is parsed once."""
    path = Path(path) if path is not None else default_path()
    try:
        mtime = path.stat().st_mtime
    except OSError as exc:
        raise DeskConfigError(f"desk config not found at {path}") from exc
    key = (str(path), mtime)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    try:
        raw = yaml.safe_load(path.read_text())
    except yaml.YAMLError as exc:
        raise DeskConfigError(f"desk config at {path} is not valid YAML: {exc}") from exc
    beside = path.parent / "skills"
    desks = parse_desks(raw, beside if beside.is_dir() else None)
    _cache.clear()
    _cache[key] = desks
    return desks


def get_desk(desk_id: str, path: Path | None = None) -> DeskSpec:
    desks = load_desks(path)
    try:
        return desks[desk_id]
    except KeyError:
        raise DeskConfigError(f"no desk named `{desk_id}`") from None


def desk_for_job(kind: str | None, project_slug: str | None,
                 desks: Mapping[str, DeskSpec]) -> str:
    """Which desk a job belongs to (spec §5.2): by its project slug, else by
    the longest matching skill-name prefix, else `platform`. Pure."""
    if project_slug:
        for desk in desks.values():
            if project_slug in desk.projects:
                return desk.id
    best: tuple[int, str] | None = None
    for desk in desks.values():
        for prefix in desk.skill_prefixes:
            if kind and kind.startswith(prefix) and (best is None or len(prefix) > best[0]):
                best = (len(prefix), desk.id)
    if best is not None:
        return best[1]
    return DEFAULT_DESK if DEFAULT_DESK in desks else next(iter(desks))
