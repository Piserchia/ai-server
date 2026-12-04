# atlas-redeploy GOTCHAS

## Runtime CHANGELOG.md pollution (2026-07-09)

A previous `atlas-redeploy` run (or another skill acting under CLAUDE.md's
"update CHANGELOG.md for every module you touched" instruction) wrote a
deploy-audit entry directly into `projects/atlas/CHANGELOG.md` — the runtime
clone. This caused the next `git pull --ff-only` to refuse with:

```
error: Your local changes to the following files would be overwritten by merge:
    CHANGELOG.md
```

**Root cause**: CLAUDE.md says "Update CHANGELOG.md for every module you
touched." A skill instance confused "module" with the atlas project itself and
wrote to the runtime clone instead of the ai-server's own CHANGELOG. The
runtime clone is **read-only** per this skill's hard rules.

**Fix for humans**:
```bash
cd "$HOME/Library/Application Support/ai-server/projects/atlas"
git branch backup-$(date +%Y%m%d)
git checkout -- CHANGELOG.md
```
Then re-trigger the redeploy.

**Prevention**: Never write to any file in `projects/atlas/` during a redeploy
run. When the CLAUDE.md write-back instruction fires at conversation end, write
to `skills/atlas-redeploy/CHANGELOG.md` or the ai-server's top-level
`CHANGELOG.md`, NOT the atlas project's CHANGELOG.

## swing/value venvs need tradingcore installed separately (2026-08-31)

`swing` and `value` depend on `tradingcore` as a peer package (not listed in
their `pyproject.toml` dependencies — stdlib+pyyaml-only ceiling). When their
venvs are freshly created (`self-heal` path), running `pytest` immediately fails
with `ModuleNotFoundError: No module named 'tradingcore'`.

**Fix**: after creating the swing or value venv (or after tradingcore changes),
install tradingcore into it explicitly:

```bash
cd "$ATLAS/swing"
.venv/bin/pip install -q -e "../tradingcore"

cd "$ATLAS/value"
.venv/bin/pip install -q -e "../tradingcore"
```

The manifest gates for swing and value use `when_paths: ["swing/", "tradingcore/"]`
and `["value/", "tradingcore/"]` — so this fix is needed whenever tradingcore
itself changes too.
- 2026-12-04: the momentum gate (`momentum/tests`) REWRITES committed
  artifacts under `momentum/evaluation/runs/H013..H015/*.json` (the H014/H015
  probe tests regenerate their evidence files with the current HEAD and
  workspace paths). After a redeploy the runtime clone shows five `M` files;
  that is test residue, not a runtime write-back — `git -C "$ATLAS" checkout
  -- momentum/evaluation/runs` restores the committed artifacts and keeps the
  next ff-only pull clean. Do not commit them anywhere.
- 2026-12-04: `tests/test_criteria_gate.py::test_real_ledger_has_no_criteria_violations`
  was red on atlas master from 2026-10-16 (card E-0057 spelled its §2a
  declaration as a heading) to 2026-12-04 (atlas `fa98705`), so every
  redeploy in that window stopped at the momentum gate — on top of the
  runtime clone's two write-back commits (parked on
  `backup-20261204-runtime-writeback`, reset to merge-base 9b29824 on owner
  instruction). Job `8a7bb431` then shipped 9b29824..fa98705 clean.
