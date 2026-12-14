#!/bin/sh
# Retry transient apt mirror failures within a twenty-minute operation budget.
set -u
[ "$#" -gt 0 ] || exit 64
started=$(date +%s)
attempt=1
work=$(mktemp)
trap 'rm -f "$work"' EXIT HUP INT TERM
while :; do
    remaining=$((1200 - ($(date +%s) - started)))
    [ "$remaining" -gt 0 ] || { echo 'Package operation exhausted its time budget' >&2; exit 1; }
    timeout "$remaining" "$@" >"$work" 2>&1
    status=$?
    cat "$work"
    [ "$status" -ne 0 ] || exit 0
    remaining=$((1200 - ($(date +%s) - started)))
    pause=$((30 * attempt))
    if [ "$attempt" -ge 5 ] || [ "$pause" -ge "$remaining" ] || ! grep -Eq \
        'Hash Sum mismatch|File has unexpected size|Connection timed out|Temporary failure resolving|Could not connect|Connection failed|502 Bad Gateway|503 Service Unavailable|504 Gateway Time-out' "$work"; then
        exit "$status"
    fi
    echo "Transient package failure; retrying in $pause seconds." >&2
    sleep "$pause"
    attempt=$((attempt + 1))
done
