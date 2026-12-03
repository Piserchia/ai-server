# Desk module

**Paths:** `src/desk/config.py` (more files land as Project Desk phase 1 proceeds — this file is completed in the plan's Task 12)

## Purpose

The Project Desk: a Postgres ledger of what each project is working on, what
is blocked and what shipped, one project-manager agent per desk, and the web
app the owner reads it in. Spec:
`docs/superpowers/specs/2026-12-02-project-desk-design.md`. Plan:
`docs/superpowers/plans/2026-12-02-project-desk-phase1.md`.

## Public interface

- `src.desk.config.load_desks(path=None) -> dict[str, DeskSpec]` — the desks of the repo-root `desk.yml`, in file order, validated. `get_desk(desk_id)`, `desk_for_job(kind, project_slug, desks) -> str` (project slug, else longest skill prefix, else `platform`).
