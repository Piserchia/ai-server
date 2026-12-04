# atlas-quant-governor — gotchas

- 2026-09-17 (birth): the DSR recompute needs the quant venv's quantlab
  import working from OUTSIDE quant/ — run it as `cd quant &&
  .venv/bin/python -c ...`, never with bare python3 (hidden-.pth gotcha
  in ~/Documents clones; fresh workspace venvs are fine).
- 2026-09-17: A-#### audit ids share the LEDGER with R-#### validation
  ids but number independently; take max A-#### + 1, never max overall.
- 2026-12-04: 2 of the 3 runs since 11-03 died at `max_turns: 40` with the
  AUDIT entry written and uncommitted. 12-01 spent calls 13–35 on the
  runner's login lapse (`\d jobs`, `\d schedules`, other jobs' audit logs,
  workspace listings) because the validate rows said `auth_expired` /
  `max_turns`. Liveness is the two queries in duty 1 and a quoted result;
  the ledger entry is committed and pushed the moment it exists; cap 60.
