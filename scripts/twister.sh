#!/usr/bin/env bash
# west twister with the repo environment; full log in build/logs/<name>.log, summary printed.
#   bash scripts/twister.sh <log name> <twister args...>
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
mkdir -p build/logs
name="$1"
shift
log="build/logs/$name.log"
west twister --inline-logs "$@" >"$log" 2>&1
rc=$?
echo "twister exit $rc ($log)"
grep -E "INFO +- (Total|[0-9]+ of [0-9]+ executed)|FAILED|ERROR" "$log" | tail -n 8 | cut -c1-220
exit $rc
