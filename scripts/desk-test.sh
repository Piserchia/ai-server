#!/bin/bash
# desk-test.sh — run ONE test or check for a Project Desk work order and put
# its real exit code on the first line of the output:
#
#     DESK-TEST exit=<code> cmd=<the command that was run>
#     <the last five lines of what it printed, both streams>
#
# usage:  bash desk-test.sh <command> [args…]
#         bash desk-test.sh '<one shell line>'      (cd, &&, pipes, VAR=value)
#
# The worker of a work order runs every test through this (skills/pm-worker),
# and src/desk/orders.py reads the first line back from the job's audit log as
# the evidence its evaluator is shown. The label after `cmd=` is written here,
# from the command that really ran, not typed by the worker.
#
# Why a script and not a shell idiom: the workspace guard treats any `>` in a
# command — `2>&1` included — as a write, and refuses a command that has one
# and also names a path under the production checkout (a project that keeps
# its virtualenv in place names one in every test command). A caller of this
# script needs no redirection of its own.
#
# Exits 0 once it has run something: the code is on the line, and a non-zero
# exit would put the shell's own error text above it. Exits 2, with no
# DESK-TEST line, when it was given nothing it can run as one command.

if [ "$#" -eq 0 ]; then
    echo "usage: bash desk-test.sh <command> [args…]   (one test or check per call)"
    exit 2
fi

case "$1" in
    cd|export|source|.|set|unset|alias)
        # `bash desk-test.sh cd app && pytest` is TWO commands to the calling
        # shell: this script would get `cd app`, and the test's exit code
        # would go nowhere.
        echo "desk-test: \`$1\` is a shell word, not a test. To use it, quote the whole line:"
        echo "  bash desk-test.sh 'cd app && pytest -q'"
        exit 2
        ;;
esac

if [ "$#" -eq 1 ] && ! command -v "$1" >/dev/null 2>&1; then
    # One argument that is not a program: a shell line. `pipefail`, so a
    # failing test cannot hide behind `| tail`.
    out=$("${BASH:-bash}" -o pipefail -c "$1" 2>&1)   # $BASH is empty when started with zsh
else
    case "$1" in
        [A-Za-z_]*=*) out=$(env "$@" 2>&1) ;;      # VAR=value in front of the command
        *)            out=$("$@" 2>&1) ;;
    esac
fi
code=$?

label=$(printf '%s' "$*" | tr '\n' ' ')
printf 'DESK-TEST exit=%s cmd=%s\n' "$code" "$label"
printf '%s\n' "$out" | tail -5
exit 0
