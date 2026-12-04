# atlas-firm-rollup — gotchas

- 2026-09-01 (build): firm venvs in ~/Documents lose editable installs to
  the UF_HIDDEN/.pth daemon — ALWAYS run
  `bash scripts/install-venv-sitecustomize.sh` after creating the venv;
  symptom is `ModuleNotFoundError: No module named 'firm'` under pytest.
- 2026-09-01 (build): `firm check` reads limits from firm/config/limits.yaml
  in YOUR clone — a rebase that touched limits is owner action, not yours;
  never edit it to make a breach go away.
- 2026-09-01 (build): swing/value books legitimately show zero positions
  (no open lots/theses) — book_coverage may warn; report it as the designed
  signal, not an error to fix.
- 2026-12-02 (owner-delegated fix): 11/16 runs since 10-26 ended
  `terminal_reason=max_turns` at the old cap of 25 — the three CLI steps had
  landed every time; the lost part was the report, spent on `$DATABASE_URL`
  (not exported into the shell; it lives in the clone's `.env`) and on
  `firm.checks` columns that do not exist (`outcome`, `value`,
  `limit_value` — the table is `day, check_name, status, details jsonb`).
  Step 4 is now ONE call, `firm.cli status` (read-only; limits, persistence
  and dark roles included); never hand-roll psql for verification.
