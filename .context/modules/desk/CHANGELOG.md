# Changelog: desk

<!-- Newest entries at top. Every session that modifies this module appends here. -->

## 2026-12-02 — Pure ledger rules

**Agent task**: Project Desk phase 1, Task 3.
**Files changed**:
- `src/desk/rules.py` — vocabularies (`ITEM_KINDS`, `ITEM_STATUSES`, `TERMINAL_STATUSES`, `BLOCKED_ON`, `SEVERITIES`, `PM_MODES`, `DESK_KINDS`), `validate_item` / `validate_status` / `validate_delivery` (sentences, not codes), `check_note` (the tick's answer in words), `needs_you_key`, `board_column`, `is_snoozed`, `parse_trailers`, `humanize_age`, `clip`, `may_system_wake`, `week_overhead_ok`, `is_desk_job`, `default_status`.
- `tests/test_desk_rules.py`.

**Why**: what a card may say and when the tick may wake a model are decisions; keeping them pure makes every one of them testable without a database.

**Side effects**: none.

## 2026-12-02 — desk.yml roster and its loader

**Agent task**: Project Desk phase 1, Task 2 (plan-2026-12-02-project-desk-phase1).
**Files changed**:
- `desk.yml` — eight desks (atlas, sportsbetting, moneymachine, pickem, baseball-bingo, content-forge, knowledge, platform): projects, repos, skill prefixes, primary documents, PM name and voice, a bench of two, and three launch cards on `platform`.
- `src/desk/config.py` — `load_desks` / `get_desk` / `desk_for_job`, frozen dataclasses, validation that names the desk and field.
- `src/config.py` — `desk_enabled`, `desk_weekly_budget_usd` (40), `desk_system_wakes_per_day` (6).
- `tests/test_desk_config.py`.

**Why**: a desk id is not a project slug (`knowledge` covers three projects, `platform` none), so the mapping has to live somewhere tracked; mutable state stays in Postgres because production is pull-only.

**Side effects**: none yet — nothing imports the loader until the store and tick land.
