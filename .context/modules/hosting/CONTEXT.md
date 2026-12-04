# Hosting module

**Paths:** `scripts/register-project.sh`, `scripts/setup-tunnel.sh`, `scripts/setup-caddy.sh`, `scripts/healthcheck-all.sh`, `scripts/schedule-monitor.sh`, `scripts/backup.sh`, `scripts/restore-drill.sh`, `scripts/cost-reconcile-run.sh` (+ the CLI it wraps, `scripts/cost-reconcile.py`), `scripts/install-launchd.sh`, `Caddyfile`, `Caddyfile.d/`, `docs/runbooks/2026-10-21-phase1-ops-hygiene.md` (the owner runbook for the by-hand ops steps); timer-script invariants are pinned by `tests/test_scripts_syntax.py` (`bash -n`, no `pipenv run` under launchd, `TIMER_SCRIPTS` = every `install_timer` call, `ALERTER_SCRIPTS` = notify-first with the curl fallback, the backup/drill/installer/runbook pins from C1)

## Purpose

Multi-project hosting on a single public domain via:
- Cloudflare named tunnel (stable `*.chrispiserchia.com`)
- Caddy reverse proxy with per-project snippets
- launchd plists for per-project service supervision
- 5-minute healthcheck loop

## Public interface

- `register-project.sh <slug> [--dry-run]` — add/update a project's hosting config. Reads `projects/<slug>/manifest.yml`, generates Caddy snippet + launchd plist(s) + DB row.
- `healthcheck-all.sh` — probe all projects (runs on 5-min timer via launchd);
  also the runner-liveness backstop, the swing watchdog and the deploy
  autopilot — two of them since 2026-11-21: `check_deploy_pending` (this
  checkout's origin/main → a `deploy-director` job) and
  `check_project_deploys` (every `projects/*/manifest.yml` with a
  dev-repo + pull-only + gated-auto delivery contract: a new commit on its
  `delivery.branch` → that project's own `delivery.deploy.skill` executor,
  `payload.project_slug` set, LPUSHed, `created_by='deploy-autopilot'`).
  One attempt per tip (`volumes/state/autodeploy-<slug>`), markdown-only
  ranges skipped, tip ≥10 min old, fast-forward only, serialized behind any
  deploy in flight (`deploy_in_flight`), one dispatch per tick; a follow-up
  judges each attempt by the executor's `deployed-sha-<slug>` marker and
  alerts the owner once when it didn't ship. `.env` switches:
  `DEPLOY_AUTOPILOT=0` (both), `DEPLOY_AUTOPILOT_PROJECTS=0`,
  `DEPLOY_AUTOPILOT_SKIP=a,b`, `DEPLOY_AUTOPILOT_INCLUDE_DOCS=1`. Its owner alerts go `notify_send` → `"$VENV_PY" -m src.notify
  send --kind ops_alert --severity critical` (direct Telegram HTTP + a
  `notifications` row as alert history) and fall back to the raw curl when
  there is no usable venv python or the CLI did not deliver (A7,
  2026-10-21). `VENV_PY`: plist export → `pipenv --venv` → virtualenvs glob,
  guarded by `import src.config` from the project root; never `pipenv run`.
- `schedule-monitor.sh` — schedule-adherence watchdog (daily 07:15 timer
  `com.assistant.schedule-monitor`; out-of-band — the scheduler must not
  watchdog itself; new timers require one `install-launchd.sh` run on prod).
  `send_dm` is notify-first with the curl fallback (severity `warn`), and
  the run counts the last 24 h of `schedule_deferred` records under
  `volumes/audit_log/schedules/` (D1's provisioning-gap stream) as a
  `FINDING deferred:` line + `deferred_24h=<n>` in the Sunday summary (A7).
- `cost-reconcile-run.sh` — weekly cost reconcile (Monday 07:30 local, timer
  `com.assistant.cost-reconcile`; Observability Phase 1 B4, 2026-10-21;
  D-P1-8: a launchd timer, not a schedule row — one `install-launchd.sh` run
  on prod installs it). `cd "$PROJECT_DIR"` first, then the §4 interpreter
  order (`VENV_PY` export → `pipenv --venv` → `~/.local/share/virtualenvs/
  <basename>-*`, guarded by `import src.config`; no interpreter = a `FATAL`
  log line + an owner DM, never a silent fallback), then
  `"$VENV_PY" scripts/cost-reconcile.py --windows 30,7 --db --seed-lane-budgets`
  appending to `volumes/logs/cost-reconcile.log`. The CLI's exit code is
  the signal: `1` = 5-minute cache writes seen (the usage-credits signature,
  spec §2.8; RESERVED — the CLI exits 1 for nothing else) → `send_alert`
  "Check claude.ai billing"; `3` = the run itself failed (the `--db` leg
  could not reach Postgres, an unexpected crash — `... failed:` line +
  traceback in the log), `2` = no audit dir → "weekly run failed (rc=N),
  read the log". `send_alert` is notify-first
  (`"$VENV_PY" -m src.notify send --kind ops_alert --severity warn`) with
  the raw-curl fallback, like `schedule-monitor.sh`'s `send_dm`. The seed it
  writes (`volumes/telemetry/lane_budget_seed.json`, trailing-7-d × 1.2,
  approximated lanes) is printed as a table for the owner to paste into
  `LANE_WEEKLY_BUDGET_JSON` at Phase 3 — nothing reads it in Phase 1.
- `setup-tunnel.sh` — one-time: create/update Cloudflare named tunnel (interactive, needs browser)
- `setup-caddy.sh` — one-time: install Caddy + base Caddyfile + launchd service
- `backup.sh` — nightly (04:00 via `com.assistant.backup`): `pg_dump assistant`
  (plain) + audit-log/log snapshot + config snapshot + the **sealed secrets
  bundle** `secrets.tar.enc` (C1, 2026-10-21: the server `.env`, the atlas
  canonical `.env` at `~/Documents/repos/atlas/.env` (`ATLAS_ENV` overrides),
  `~/.cloudflared/{config.yml,cert.pem,*.json}`; `openssl enc -aes-256-cbc
  -pbkdf2 -iter 200000` with `BACKUP_SEAL_KEY` → `~/.config/ai-server/
  backup-seal.key`; no key = `seal SKIP`, never fatal; the plain `.env` never
  enters the tarball) → `volumes/backups/backup-<date>.tar.gz`; **atlas dump**
  (D-P1-6): `pg_dump -Fc atlas` → `volumes/backups/atlas-<date>.dump` beside
  the tarball when `pg_database` has the DB (`atlas dump OK (<size>)` /
  `WARN atlas dump failed` / `atlas dump SKIP`), local keep 7 d. Off-site to
  Cloudflare R2 (`r2:ai-server-backups/`) via `rclone`: the tarball nightly +
  `rclone delete --min-age 60d --include 'backup-*.tar.gz'`, the atlas dump
  on **Sundays only** + `--min-age 35d --include 'atlas-*'`; guarded — absent
  `rclone`/`r2:` remote (`offsite SKIP`) or a failed upload never fails the
  local backup. Local retention 60 d for tarballs (`-mtime +60`). Every step
  after `pg_dump assistant` is `if …; else log; fi` under `set -euo pipefail`.
  `server-upkeep` alerts if the newest remote object is > 48h old.
- `restore-drill.sh [tarball]` — OWNER-RUN on prod (C1; the Phase-1 exit
  criterion "the restore drill passes"): restores the newest tarball's
  `db.sql` into `restore_drill_assistant` and the newest `atlas-*.dump`
  (`pg_restore --no-owner --no-privileges`) into `restore_drill_atlas`,
  counts `jobs` rows and the first atlas base table, unseals the bundle
  (names counted, values never printed), checks the off-site copy; prints
  one `PASS`/`WARN`/`FAIL` line per leg + a verdict, exit 0 (WARNs allowed)
  / 1 (any FAIL), one `restore-drill … result=` line in `backup.log`; drops
  both throwaways on exit. WARN = no dump / no bundle / no key / no `r2:`;
  FAIL = a DB leg will not restore, 0 jobs, or a present key cannot unseal.
  PATH is appended (not prepended) so the operator's shell — and the test's
  fake pg tools — win. First run on this host before runbook §2/§3: PASS
  with two WARNs.
- `install-launchd.sh [timers-only|uninstall]` — services + timers; `timers-only`
  (C1) re-renders and reloads only the timer plists (no runner/web/bot
  restart). Service plists carry `DISABLE_ERROR_REPORTING=1` / `DISABLE_TELEMETRY=1`
  too since E7 (2026-10-29; applied on the next full install). `install_timer` writes an `EnvironmentVariables` dict (`PATH`
  with `${VENV_DIR}/bin`, `VENV_PY`, `DISABLE_ERROR_REPORTING=1`,
  `DISABLE_TELEMETRY=1`; never a credential). Every `ProgramArguments`
  string escapes `&&` as `&amp;&amp;` (a raw `&&` is not XML — 10 of 14
  prod plists failed `plutil -p`); timer plists pick it up on `timers-only`,
  service plists on the next full install.

## Manifest schema

Each project declares a `manifest.yml` with:

```yaml
slug: <string>          # Unique identifier, used in DB and Caddy
name: <string>          # Human name
mission: <string>       # One-line project purpose
type: static|service|api
subdomain: <string>     # <subdomain>.chrispiserchia.com
web_root: <string>      # (static only) subdirectory to serve
web_strategy: native-web|legacy-shim|companion|planned
platforms:
  primary: ios|web|cli|api|library
  web: native|planned|not-applicable
port: <int>             # (service/api only)
healthcheck: <path>     # (service/api only)
start_command: <string> # (service/api only)
services:               # (optional) additional sub-services
  - name: <string>
    port: <int>
    start_command: <string>
    healthcheck: <path>
    path_prefix: <string>   # Caddy handle_path prefix
    api_routes: [<glob>]    # Caddy handle rules (no path stripping)

delivery:                 # (2026-07-27) machine-readable delivery contract —
                          # the runner enforces this (cwd scoping, deploy gate).
                          # Parsed by src/registry/manifest.py; a manifest with
                          # NO delivery block derives a legacy in-place default.
  topology: dev-repo|in-place|content
  dev_repo: <path>        # required iff topology: dev-repo (e.g. ~/Documents/repos/<slug>)
  runtime_clone: pull-only|writable   # dev-repo ⇒ pull-only (enforced)
  branch: <string>
  deployable: <bool>      # content ⇒ must be false; true ⇒ requires ≥1 gate
  env_files: [<path>, …]  # (2026-08-10) gitignored secrets (e.g. ".env") copied
                          # from the canonical checkout into each per-job
                          # workspace clone. Relative in-repo paths only —
                          # absolute/~/traversal/symlinks refused (validated in
                          # manifest.py + runner/workspaces.provision_env_files)
  deploy:
    skill: project-redeploy           # generic engine; or a bespoke skill
    autonomy: gated-auto|human-approval|manual-only
    gates:                            # ordered; red test/build STOPS the deploy
      - kind: test        cmd: <string>
      - kind: build       cmd: <string>   when_paths: [<glob>, ...]
      - kind: healthcheck path: <path>    expect: <int>
      - kind: command     cmd: <string>
    services: [<launchd-suffix>, ...]
    migrate: <string>                 # optional idempotent migrate command
```

**Topology (2026-07-27):** dev-repo projects are worked in a canonical repo
outside the ai-server tree (`~/Documents/repos/<slug>`) and deployed into a
pull-only `projects/<slug>` runtime clone; the runner scopes code sessions to
the dev repo and guard-denies runtime-clone writes. See
`docs/superpowers/plans/2026-07-27-project-delivery-segregation.md`.

## Project documentation standard

Every project in `projects/` should have:
- `manifest.yml` — machine-readable hosting config (parsed by scripts)
- `.context/CONTEXT.md` — human + AI readable with standard sections:
  - **Mission**: what the project does, who it's for
  - **Platforms**: primary platform + web serving relationship
  - **Web Serving**: how it's exposed on chrispiserchia.com
  - **Architecture**: tech stack, key modules, data flow
  - **Status**: what works, what's planned
- `CLAUDE.md` — session directive pointing to `.context/`

The distinction between Mission and Web Serving prevents the hosting concern from overwriting the project's original goals.

## Dependencies

- `caddy`, `cloudflared`, `yq`, `gh` (brew-installed)
- `psql` (already there from Phase 1)

## Traffic flow

```
Internet → Cloudflare edge (TLS termination)
  → cloudflared tunnel (encrypted end-to-end)
  → Caddy localhost:80 (HTTP, no TLS)
  → per-project reverse_proxy or file_server
```

**Why HTTP on localhost**: Caddy's `tls internal` generates certs via a local CA,
but the root cert can't be installed into macOS trust store without sudo. This
causes TLS handshake failures when cloudflared connects. Since the tunnel itself
is already encrypted, the localhost hop doesn't need TLS.

**Visitor IPs: both hops must be trusted, in both directions.** Every hop in
that chain after Cloudflare is loopback, and each end defaults to distrusting
it:

- **Caddy** (`Caddyfile` global options → `servers { trusted_proxies static
  127.0.0.1/32 ::1/128 }`). cloudflared dials Caddy from 127.0.0.1, so from
  Caddy's point of view every request in the world arrives from the same
  untrusted peer. Caddy treats an untrusted peer's `X-Forwarded-For` as
  spoofable and **replaces** it with the peer address rather than appending
  to it — so Cloudflare's `CF-Connecting-IP`-derived XFF is discarded at the
  door and every app downstream sees 127.0.0.1. Added 2026-09-10; see
  Gotchas.
- **The app** (`--forwarded-allow-ips '127.0.0.1,::1'` in the project's
  `start_command`, for uvicorn apps). Same logic one hop later: uvicorn only
  honours `X-Forwarded-For` from a peer it trusts, and its peer is Caddy on
  loopback. **List BOTH loopback forms** — see below.

**Why `::1` and not just `127.0.0.1`:** cloudflared's ingress targets
`http://localhost:80`, and macOS resolves `localhost` to `::1` first, so the
cloudflared→Caddy hop is IPv6 loopback. Caddy therefore appends `::1` (not
`127.0.0.1`) to the forwarded chain, leaving
`X-Forwarded-For: <real visitor>, ::1`. uvicorn's `ProxyHeadersMiddleware`
walks that chain **from the right** and returns the first host it does not
trust — so with only `127.0.0.1` trusted it stops on `::1` and reports THAT
as the client.

Fix only one hop and visitor IPs still die, and they die *looking fixed*:

| Caddy `trusted_proxies` | app `--forwarded-allow-ips` | app sees |
|---|---|---|
| absent | `127.0.0.1` | `127.0.0.1` — Caddy replaced the header |
| set | `127.0.0.1` | `::1` — uvicorn stopped one hop short |
| set | `127.0.0.1,::1` | the real visitor IP ✓ |

All three of those serve traffic perfectly and only the third is correct.
Anything keyed on client IP (per-IP rate limits, abuse throttles, geo logic)
silently degrades into ONE shared bucket for every visitor in the first two
rows — the app keeps working, the caps just apply to the whole internet at
once. **Verify by log, never by reasoning**: hit the public URL and read the
project's `volumes/logs/project.<slug>.out.log`; the client must be a real
public IP. A `:0` port on that line is normal (it means the address came
from the forwarded header, which is exactly what you want).

Trusting `X-Forwarded-For` does **not** open a spoofing hole here:
Cloudflare overwrites any client-supplied `X-Forwarded-For` with the true
connecting IP, and Caddy's trust is scoped to loopback, which nothing
off-box can occupy. Verified 2026-09-10 by sending a forged
`X-Forwarded-For: 203.0.113.99` from off-box — the log still recorded the
real origin IP.

## External monitoring

- `Caddyfile.d/health.conf` exposes **only** `/health` at `health.chrispiserchia.com`
  (everything else 404s) — an unauthenticated public liveness URL.
- `ops/heartbeat-worker/` is a Cloudflare Worker (Cron Trigger, every 5 min) that polls
  that URL and Telegram-DMs on outage/recovery. It runs on Cloudflare's edge,
  independent of the Mac, so a dead runner / sleeping Mac / dropped tunnel produces an
  alert instead of silence. Deploy + secrets: see `ops/heartbeat-worker/README.md`.

## Public hostname and the API (2026-12-02)

`chrispiserchia.com` (the apex) serves `static/` and forwards exactly one API
path to the gateway: `/api/projects/public`, the landing page's only call.
Every other `/api/…` path — the jobs API, the Project Desk's `/api/desk/*` —
is served on `dashboard.chrispiserchia.com` only. A Caddyfile change needs
`caddy reload --config ./Caddyfile` on the server; a deploy does not do it.

## Gotchas

- `cloudflared tunnel login` needs a browser. Run at the Mac's console, not over SSH.
- `cloudflared tunnel route dns` is idempotent; it errors "already exists" which we grep out.
- Caddy's `tls internal` generates certs on first-request — first hit after restart can be slow (~500ms).
- `launchctl load -w` is needed (not just `load`) to override the disabled flag from a previous unload.
- If you edit `Caddyfile.d/*.conf` by hand, `caddy reload --config ./Caddyfile` picks it up without downtime.
- Multi-service projects generate separate launchd plists per sub-service (e.g., `com.assistant.project.market-tracker-stocks.plist`).
- `handle_path` strips the prefix before forwarding. API routes that need the full path use `handle` instead.
- **A per-IP rate limit that never seems to trigger per-IP is this.** Caddy
  needs `trusted_proxies` for the loopback cloudflared hop or it discards
  Cloudflare's `X-Forwarded-For` (see Traffic flow above). Confirmed live on
  2026-09-10: every line in `volumes/logs/project.pickem.out.log` read
  `INFO: 127.0.0.1:<port> - "GET /healthz"` for real internet visitors, so
  pickem's per-IP analysis cap was one bucket shared by the whole league.
  BOTH hops needed fixing: Caddy's `trusted_proxies` (or the chain dies at
  Caddy) AND the app's `--forwarded-allow-ips '127.0.0.1,::1'` (cloudflared
  reaches Caddy over `::1` on macOS, so app-side `127.0.0.1` alone stops one
  hop short — the `::1:0` half-fixed state below). Fixing either end alone
  reads as fixed in a naive check and is not.
- **`setup-caddy.sh` regenerates the base `Caddyfile` from a template that does
  NOT carry `trusted_proxies`** (nor the apex landing-page / www-redirect
  blocks the tracked file has). It is a one-time bootstrap script; re-running
  it on a live host silently reverts this fix. Restore from git after any run.
- The visitor IP is only as good as the last hop that agreed to pass it on:
  when adding a NEW service, give it `--forwarded-allow-ips '127.0.0.1,::1'`
  (or the framework equivalent) in its manifest `start_command` — **both**
  loopback forms, because cloudflared reaches Caddy over `::1` on macOS.
  Caddy's side is now global and needs no per-project work. Changing a
  manifest `start_command` only takes effect after
  `./scripts/register-project.sh <slug>` regenerates the launchd plist.
- **`::1:0` in a project log is the half-fixed state**, not a healthy one: it
  means Caddy is forwarding the chain but the app trusts only `127.0.0.1` and
  stopped one hop short. Per-IP limits are still collapsed league-wide. See
  the table under Traffic flow.
