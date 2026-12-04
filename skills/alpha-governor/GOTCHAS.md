# alpha-governor gotchas

- (2026-09-14, design) Workspace-isolated ON PURPOSE, unlike the weekly
  vertical governors (atlas-trader-evaluate et al. run in the shared
  dev clone): this governor writes only ledger AUDIT appends and
  dispatches, and the clone posture avoids adding it to
  UNISOLATED_WRITER_ALLOWLIST in scripts/lint_docs.py (protected path).
  Do not "normalize" it to the shared-clone posture.
- (2026-09-14, design) jobs.payload is queried with `->>` — if the
  column were ever migrated from JSON, revisit the liveness queries.
- (2026-12-04) 9 of 69 runs since 10-22 ended `max_turns` at the old cap
  of 50 (`num_turns` 51), every one with its E-#### entry appended and
  uncommitted. The 12-04 trace spent calls 20–28 on `\d schedules` /
  schema guessing and 29–48 grepping the 2.6 MB ledger for earlier
  phrasings of the budget line. The ledger commit now goes out the moment
  the entry exists, housekeeping is a second commit, cap 80.
