# atlas-build — gotchas

Lessons from scheduled build runs. Append-only; mechanical, not rule changes.

- **Bootstrap the venv with `python3.12` explicitly, not `python3`** (2026-09-01).
  On the Mini the bare `python3 -m venv .venv` picks system Python **3.9.6**,
  whose pip (21.2.4) can't do PEP 660 editable installs and which fails
  `atlas-dash requires >=3.12` anyway. The `[ -d .venv ] || python3 -m venv`
  bootstrap line silently builds a dead 3.9 venv. Use
  `python3.12 -m venv .venv && .venv/bin/python -m pip install -U pip` before
  the editable install. `python3.12` is on PATH (3.12.13).
  - **Addendum (2026-10-20):** in the isolated per-job workspace clone,
    bare `python3.12` was NOT on PATH and `/opt/homebrew/bin/python3`
    resolved to **3.14.3** (also incompatible). The working interpreter was
    `~/.pyenv/versions/3.12.13/bin/python3.12` — recreate the venv with it
    (`rm -rf dashboard/.venv && ~/.pyenv/versions/3.12.13/bin/python3.12 -m
    venv dashboard/.venv`). The default `python3` is still 3.9.6, so the
    skill's `[ -d .venv ] || python3 -m venv` line builds a dead 3.9 venv on
    first run — delete and recreate rather than trusting the guard.

- **`.env`'s `DATABASE_URL` is only set inside the same shell that sourced it**
  (2026-09-01). The Bash tool does NOT persist env between calls, so
  `set -a; source .env; set +a` must be in the *same* command as anything
  reading `DATABASE_URL` (scanner, `atlas-dash gaps`, pytest). A separate later
  call sees it unset — the glossary scanner then silently falls back to the
  stale `terms.json` registry and reports phantom "undefined" terms that are
  actually defined in the migrated DB.

- **The dashboard `clean` fixture truncates `glossary`** (it's in
  `DASH_TABLES`), so a DB-backed glossary test that reads the session table
  directly sees it empty once any `clean`-using test has run. Re-seed the term
  set from the migrations' `INSERT INTO glossary` statements inside a
  `psycopg` `force_rollback` transaction (see `test_glossary_audit.py`) —
  faithful to production's DB source and side-effect-free.

- **A `[build:*]` fix item may cite a gap that is still `triaged`, not
  `specced`** (2026-09-11, gap 7e2612e7). The builder's ONLY ledger edge is
  `specced → built`; do NOT run `gaps-set ... built` on a `triaged` gap — that
  skips the scout's step and violates the ladder. Just carry `Gap: <uuid8>` in
  the commit footer; the evaluator owns that gap's lifecycle and grades the
  footered commit Monday. `gaps-set built` is only for `specced` pipeline
  items whose spec block you built to.

- **A scout matrix-row commit can leave the whole suite RED via a missing
  glossary seed** (2026-10-02, recurrence of the 2026-09-23 `0055` case). The
  glossary-audit scanner reads coverage-matrix row names as referenced terms, so
  a scout that adds a `FEED_SPECCED` row without shipping the companion
  `*_glossary_*.sql` seed turns `test_zero_undefined_terms` red — and a red
  dashboard suite blocks EVERY `atlas_redeploy` (old code keeps serving), not
  just the offending sector. When the pre-build suite is red on a term you did
  NOT add (here `shares-outstanding-growth-yoy` from scout `516c42c`), it is a
  pre-existing blocker: green it with a small additive glossary seed migration
  (idempotent `ON CONFLICT DO NOTHING`, symmetric down, cross-link only to terms
  already in the glossary) — same pattern as `0055` — rather than blocking your
  own item. This is the established loop convention, not scope creep; document it
  as collateral in the commit body and PROGRESS.

- **Bootstrap picks the wrong Python if `python3` is 3.9** (2026-09-11). A
  fresh workspace's `python3` may resolve to the system 3.9 — the editable
  install then fails with "editable mode requires a setuptools-based build"
  and any venv built on it runs the suite on the wrong interpreter. Build the
  venv from the 3.12 the dev clone uses:
  `~/.local/share/virtualenvs/ai-server-*/bin/python3.12 -m venv .venv` (or the
  dev clone's `dashboard/.venv/bin/python3.12`), then `pip install -q -e
  '.[dev,feeds]' -e ../engine`.

## Commit and push EARLY, not last — two whole build slots were lost to this (2026-10-12)

The single most expensive defect the loop has recorded. Both builds in the 10-06/10-09 window
built the **same** item (crypto perp funding/OI, gap `86a7ed6e`) to a genuinely finished state
and shipped **nothing**:

| job | ran | got to | landed |
|---|---|---|---|
| `2d4dba59` (10-06) | 1068 s | `515 passed`, verify-pipeline evidence, code-review **APPROVED** (+ a nit fixed and re-tested) | **0 commits** |
| `bdfacc6a` (10-09) | 1229 s | `514 passed`, live OKX probe, secrets grep, code-review **APPROVED** | **0 commits** |

Both `result.summary` strings end mid-sentence at exactly the write step — *"Now updating the
PROGRESS review line…"* / *"Let me record the verdict and add the CHANGELOG entry."* — then stop.
`status` is `completed` on both, `review_outcome` is NULL on both, no failure trigger fired, and
`git log --grep='^Loop-Item:'` is empty for the window. ~37 minutes of correct Opus work, twice,
discarded; the gap is now **61 days** `specced` having been successfully built **twice**.

This is the same class the alpha-lab governor has filed four times ([E-0142] "three jobs in 17 h
finished `completed` and left NOTHING, **because all three were going to commit LAST**", [E-0152],
[E-0154], [E-0155]). The runner-side cause (session/output envelope) is **not fixable from this
repo**. What *is* fixable here is the ordering, and that is a build-protocol change:

- **Commit as soon as the code + tests are green, before the verify/review/PROGRESS prose.**
  A commit is cheap and amendable; a lost session is not. LOOP.md §4.3 wants one commit carrying
  everything, and you can still deliver that — commit early, then `git commit --amend` (or a
  second commit) as the evidence, review verdict and CHANGELOG land. One commit at the END is a
  single point of failure sitting after the 15 most token-expensive minutes of the run.
- **Push the moment the first commit exists.** R3 in LOOP.md §5 is explicitly designed for
  "died after push, before the DB transitions" and recovers it mechanically on the next run.
  There is **no** recovery path for "died before push" except rebuilding from scratch — which is
  precisely what happened twice here.
- Treat the workspace clone as disposable but the **pushed commit as the only durable artifact**.
  Nothing you hold only in the workspace survives a dark completion, and a dark completion does
  not look like a failure in any column the scheduler reads.

Corollary when grading, for the evaluator: never infer a build shipped from `status=completed` or
from a long runtime. The only proof is a commit on `origin/master`.
