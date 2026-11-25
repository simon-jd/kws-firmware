#!/usr/bin/env bash
# Run the already built QEMU app for N seconds (wall clock), console to build/logs/qemu-run.log.
#   bash scripts/qemu-run.sh [seconds] [build dir] [script]
# script: lines "<delay s> <shell command>", typed into the console in order (e.g. "5 kws stats").
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=env.sh
source "$ROOT/scripts/env.sh"
cd "$ROOT"
secs="${1:-30}"
dir="${2:-build/app-qemu-m33}"
script="${3:-}"
log=build/logs/qemu-run.log
mkdir -p build/logs
feed() {
	if [ -n "$script" ]; then
		while read -r d cmd; do
			[ -z "$d" ] && continue
			sleep "$d"
			printf '%s\r' "$cmd"
		done < "$script"
	fi
	sleep "$secs"
}
stop_qemu() {
	# timeout kills west/ninja, not the qemu grandchild: stop it through its pidfile.
	if [ -s "$dir/qemu.pid" ]; then
		kill "$(cat "$dir/qemu.pid")" 2>/dev/null
		rm -f "$dir/qemu.pid"
	fi
}
stop_qemu
feed | timeout --foreground -k 5 "$secs" west build -d "$dir" -t run > "$log" 2>&1
stop_qemu
echo "qemu ran ${secs}s: $(grep -c 'KWS R' "$log") R lines, $(grep -c 'KWS S' "$log") S lines ($log)"
grep -m1 'KWS V' "$log"
grep 'KWS E' "$log" | head -3
grep 'KWS S' "$log" | tail -n 2
