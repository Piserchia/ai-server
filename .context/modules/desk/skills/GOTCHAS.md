# Gotchas

> **What this file is for**: Non-obvious traps, unexpected behaviors, and things that look like they should work but don't.
>
> **When to add an entry here**: When a session hit a trap — something implicit, an ordering requirement, a race condition, an environment-specific behavior — that a future session should know about before making similar changes.
>
> Append entries newest-first. Each entry should include a date header,
> the symptom or pattern, the fix or approach, and (when possible) a
> reference to the audit log that led to the finding.
>
> This file is seeded empty. Claude sessions working in this module should
> append here when they learn something reusable (see `.context/PROTOCOL.md`).

<!-- Append entries below this marker. Do not delete the marker. -->
<!-- APPEND_ENTRIES_BELOW -->

## 2026-12-02 — Running the opt-in database tests safely

`AI_SERVER_RUN_DB_TESTS=1` switches off the conftest guard that dead-ends the
DSN, and the dev `.env` DSN is the production database. The desk fixtures
(`tests/desk_pg.py`) and the migration test both REPLACE the database name
with a throwaway one, so pass a DSN whose database does not exist:

```bash
REAL=$(grep -E '^POSTGRES_DSN=' .env | cut -d= -f2-)
POSTGRES_DSN="${REAL%/*}/aiserver_never_prod" AI_SERVER_RUN_DB_TESTS=1 \
  pytest tests/test_desk_store_pg.py tests/test_migrations.py::test_migrations_apply_cleanly
```

Never run the whole suite with the flag and the real DSN: any test that
forgot to patch a session would write to production (it happened once,
2026-10-22).

