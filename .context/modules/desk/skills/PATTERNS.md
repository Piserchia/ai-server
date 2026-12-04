# Patterns

> **What this file is for**: Correct, reusable patterns for extending or working within this module.
>
> **When to add an entry here**: When a session figured out the right way to add a feature, integrate with another module, or extend an existing abstraction — and that right way isn't obvious from the code alone.
>
> Append entries newest-first. Each entry should include a date header,
> the symptom or pattern, the fix or approach, and (when possible) a
> reference to the audit log that led to the finding.
>
> This file is seeded empty. Claude sessions working in this module should
> append here when they learn something reusable (see `.context/PROTOCOL.md`).

<!-- Append entries below this marker. Do not delete the marker. -->
<!-- APPEND_ENTRIES_BELOW -->


## 2026-12-02 — Working on the Desk app without touching the real ledger

```bash
createdb -O <user> aiserver_desk_demo_ui     # owned by the role in the DSN (see below)
export POSTGRES_DSN='postgresql+asyncpg://<user>@localhost:5432/aiserver_desk_demo_ui'
python scripts/desk-demo-seed.py             # migrates the demo db, inserts three busy desks
python scripts/desk-demo-server.py 8097 &    # demo db + in-memory Redis, no login, loopback
node scripts/desk-drive.mjs http://127.0.0.1:8097 /tmp/desk-shots   # 43 checks, 4 screenshots
dropdb aiserver_desk_demo_ui
```

All three refuse a database whose name does not start with `aiserver_desk_demo_`.
Create the database OWNED by the role in the DSN (`createdb -O`): one created by your
own login leaves that role without rights on schema `public`, and the seed dies in
the first migration with "permission denied for schema public".
Since phase 2 the seed also gives `pickem` a request with three work orders (passed,
in its fix round, held), a deploy question and a delivery, and the driver checks the
order timeline, delivery feedback and Approve.
The driver changes the demo data, so re-seed an emptied database before a second
run. For a phone-width screenshot wrap the page in a 390-px `<iframe>`: headless
Chrome will not make its own window that narrow.

## 2026-12-02 — Adding a PM tool

1. Handler in `src/desk/tools.py`: `async def name(ctx, args) -> dict`; call `_require_pm(ctx)`; check every id with `_own_item` (desk scope); raise `ToolRefused("sentence")`; log with `_log`.
2. Add a `ToolSpec` to `TOOL_SPECS` with a FULL JSON Schema (`_schema(props, required)`): the SDK marks every key of a bare `{name: type}` schema as required.
3. Explain it in `skills/pm/SKILL.md` (`tests/test_desk_skill.py` fails until every tool name appears there).
4. Nothing to do in `mcp_desk.py` or `session.py`: `TOOL_NAMES` is derived.

## 2026-12-02 — Adding a store function

Add it to `src/desk/store.py` (decorated `@_ledger`) AND to `tests/desk_fakes.FakeStore` with the same parameters — `tests/test_desk_fakes.py` fails otherwise. Round-trip it in `tests/test_desk_store_pg.py`.
