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

## 2026-12-03 — Manager-written text in a Telegram message must not be tappable

Telegram turns `/word`, `@name`, `#tag` and anything that looks like an
address into a tappable entity even in a message sent without a parse mode,
and a tapped `/command` in a private chat is SENT to the bot at once — as
the owner. A card title is written by a manager that reads untrusted text
(files, commit messages, web research), so an alert that quoted it verbatim
would give that text a one-tap path to the bot, and a believable link under
a "needs you" header.

`rules._alert_plain` therefore drops any address with a scheme and puts a
zero-width space after a leading `/ @ # $` and after a dot between two word
characters. The only link in an alert is the one the tick builds from
`DESK_PUBLIC_URL`, the desk id and the card id. Any future producer that puts
agent-written text into a notice needs the same treatment; the outbox does
not do it for you.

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

