#!/usr/bin/env bash
# rom_report + ram_report for an already built app dir; full reports in build/logs, top-level lines printed.
#   bash scripts/footprint.sh [app build dir]   (default: build/app-frdm-mcuboot/app)
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
dir="${1:-build/app-frdm-mcuboot/app}"
mkdir -p build/logs
for r in rom ram; do
	log="build/logs/footprint-$r.log"
	if ! west build -d "$dir" -t "${r}_report" >"$log" 2>&1; then
		echo "${r}_report FAILED ($log)"
		tail -n 5 "$log"
		exit 1
	fi
	echo "== ${r}_report ($log)"
	# depth-1 tree entries (├── / └── at column 0 after the Root line) and the total
	grep -a -E '^(Root|[├└]── )' "$log" | sed 's/\x1b\[[0-9;]*m//g' | cut -c1-110
done
