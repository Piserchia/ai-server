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

`rules._alert_plain` therefore (1) collapses whitespace and drops invisible
format and control characters, (2) replaces an address with a scheme by a
marker, and (3) puts a zero-width space after EVERY `/ @ # $ .`, with no look
at the neighbouring character. The first version only broke a sigil that was
followed by a word character, and review found the hole: Telegram deletes
U+202A-202E, U+030A, U+0333 and U+033F before it looks for entities, so
`/<U+202E>resume` passed the filter and arrived as a tappable `/resume`
(which lifts the quota pause in one tap). `_tg://...` glued to a word
character and `evil<U+FE0F>.com` got through the same way. The reviewer
checked the unconditional rule against a port of TDLib's parser (zero leaks
over 400,000 fuzz strings); nobody sent a live message, so client behaviour
is inferred from that source.

Not covered: phone numbers, bank-card numbers and TON addresses, which
Telegram also makes tappable. None of them sends anything to the bot.

The only link in an alert is the one the tick builds from `DESK_PUBLIC_URL`,
the desk id and the card id. Any future producer that puts agent-written
text into a notice needs the same treatment; the outbox does not do it for
you.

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

