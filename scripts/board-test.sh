#!/usr/bin/env bash
# Board milestone tests (tests/board). Log: build/logs/board-<name>.log; prints the pytest summary.
#   bash scripts/board-test.sh <name> [pytest args]
#   bash scripts/board-test.sh m0 -m m0 --build-dir build/app-frdm-mcuboot
#   bash scripts/board-test.sh selftest --qemu build/app-qemu-m33 --duration 20     (no board)
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
name="${1:?name}"; shift
log="build/logs/board-$name.log"
mkdir -p build/logs
python -m pytest tests/board -p no:cacheprovider -rs "$@" > "$log" 2>&1
rc=$?
grep -E "^(FAILED|ERROR|SKIPPED)|passed|failed|error" "$log" | tail -15
exit "$rc"
