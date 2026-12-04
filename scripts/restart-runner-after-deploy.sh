#!/usr/bin/env bash
# restart-runner-after-deploy.sh — restart the runner once the deploy job that
# asked for it has recorded itself.
#
# The deploy session runs INSIDE the runner, so restarting the runner kills
# that session. The skill used to schedule the restart with a fixed delay
# ("sleep 20"); a session that went on working past it was killed mid-sentence
# (exit 143). On 2026-12-03 that turned a deploy which had succeeded into a
# job recorded `failed`, a failed-deploy message to the owner and a pointless
# re-run. This script waits for the fact instead of guessing a time: no
# `server-deploy` job is `running` any more.
#
# It ALWAYS restarts in the end. By the time it is started the new code is
# pulled and the web and bot already run it, so a session that hangs must not
# leave the runner on the old code. An answer it cannot read (no psql, no
# database) is treated as "still running", never as "finished".
#
# Usage, from the deploy session (skills/server-deploy/SKILL.md step 4):
#   { cd "$SRV" && nohup bash scripts/restart-runner-after-deploy.sh; } >/dev/null 2>&1 &
#
# Tunables (environment; the tests set them):
#   RESTART_POLL_S     seconds between checks                  (2)
#   RESTART_MAX_POLLS  checks before restarting regardless      (120 = 4 min)
#   RESTART_SETTLE_S   pause between "finished" and the second look (5: the
#                      job's row, its outbox row and its audit line are
#                      written by then; the bot sends the notice itself)
#   RESTART_DB         database name                            (assistant)
#   RESTART_LOG        the log; its directory also holds the lock
set -u

POLL_S="${RESTART_POLL_S:-2}"
MAX_POLLS="${RESTART_MAX_POLLS:-120}"
SETTLE_S="${RESTART_SETTLE_S:-5}"
DB="${RESTART_DB:-assistant}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG="${RESTART_LOG:-$HERE/../volumes/logs/runner-restart.log}"
LOCK="$(dirname "$LOG")/runner-restart.lock"
STALE_LOCK_MIN=15

# launchd's PATH is short; psql lives with Homebrew. Appended, never
# prepended: whatever the caller put first on PATH wins.
PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"

SQL="SELECT count(*) FROM jobs WHERE status='running' AND (kind IN ('server-deploy','server_deploy') OR resolved_skill='server-deploy')"

log() {
    echo "$(date -u +%FT%TZ) restart-runner-after-deploy[$$]: $*" >> "$LOG" 2>/dev/null || true
}

# How many deploy jobs are running. Empty when the database cannot be asked.
# Bounded: a connection or a statement that hangs must not hold the restart.
running_deploys() {
    PGCONNECT_TIMEOUT=5 PGOPTIONS='-c statement_timeout=5000' \
        psql -X "$DB" -tAc "$SQL" 2>/dev/null | tr -d '[:space:]'
}

log "started"

# One instance at a time: two would kickstart seconds apart, and the second
# would kill the fresh runner's first job. A lock older than STALE_LOCK_MIN
# minutes is a dead instance's. No lock directory at all (no log dir) is not a
# reason to skip the restart.
have_lock=0
if mkdir "$LOCK" 2>/dev/null; then
    have_lock=1
elif [[ -d "$LOCK" ]]; then
    if [[ -n "$(find "$LOCK" -maxdepth 0 -mmin "+$STALE_LOCK_MIN" 2>/dev/null)" ]]; then
        rmdir "$LOCK" 2>/dev/null
        mkdir "$LOCK" 2>/dev/null && have_lock=1
        log "took over a stale lock"
    else
        log "another instance is already waiting to restart the runner; exiting"
        exit 0
    fi
fi
(( have_lock )) && trap 'rmdir "$LOCK" 2>/dev/null' EXIT

polls=0
reason="max wait reached"
while (( polls < MAX_POLLS )); do
    polls=$((polls + 1))
    if [[ "$(running_deploys)" == "0" ]]; then
        sleep "$SETTLE_S"
        # Look again. If the job FAILED rather than finished, its retry is
        # running by now, and restarting would kill that one instead.
        if [[ "$(running_deploys)" == "0" ]]; then
            reason="deploy job finished"
            break
        fi
        continue
    fi
    sleep "$POLL_S"
done

log "restarting the runner ($reason, $polls check(s))"
launchctl kickstart -k "gui/$(id -u)/com.assistant.runner"
log "launchctl exited $?"
exit 0
