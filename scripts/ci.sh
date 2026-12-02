#!/usr/bin/env bash
# Host-side CI: unit tests that need no board.
#   bash scripts/ci.sh [fast|twister|host|ml|board-selftest|all]   (default: all; fast = host + lib/kwscore twister)
# Logs go to build/logs/ci-<step>.log; only summaries are printed.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
mkdir -p build/logs

step_twister() {
	local log=build/logs/ci-twister.log
	if west twister -T "$PWD/tests/kwscore" -T "$PWD/app" -p qemu_cortex_m3 -p mps2/an521/cpu0 -p frdm_mcxn947/mcxn947/cpu0 \
		-O build/twister-ci --clobber-output --inline-logs >"$log" 2>&1; then
		grep -E 'INFO +- [0-9]+ of [0-9]+ executed test configurations passed|test cases passed' "$log" | tail -n 2
	else
		grep -E 'FAILED|ERROR|Assertion failed|test configurations passed' "$log" | head -n 30
		echo "twister FAILED, see $log"
		return 1
	fi
}

step_fast() {
	# The per-commit set: host tests plus the lib/kwscore unit tests on QEMU (no app pipeline, no board builds).
	local log=build/logs/ci-fast.log
	step_host
	if west twister -T "$PWD/tests/kwscore" -p qemu_cortex_m3 -p mps2/an521/cpu0 \
		-O build/twister-fast --clobber-output --inline-logs >"$log" 2>&1; then
		grep -E 'INFO +- [0-9]+ of [0-9]+ executed test configurations passed|test cases passed' "$log" | tail -n 2
	else
		grep -E 'FAILED|ERROR|Assertion failed|test configurations passed' "$log" | head -n 30
		echo "twister (fast) FAILED, see $log"
		return 1
	fi
}

step_host() {
	local log=build/logs/ci-host.log
	if [ -d host/tests ]; then
		.venv/bin/python -m pytest -q host/tests >"$log" 2>&1 || { tail -n 30 "$log"; return 1; }
		tail -n 1 "$log"
	fi
}

step_ml() {
	local log=build/logs/ci-ml.log
	if [ -d ml/tests ]; then
		# TF may touch the shared GPU: take its lock (dataset-dependent tests skip when data/ is absent)
		flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m pytest -q -p no:cacheprovider tests \
			>"$log" 2>&1 || { tail -n 30 "$log"; return 1; }
		tail -n 1 "$log"
	fi
}

step_board_selftest() {
	# tests/board against QEMU builds (no board): harness, parsers, milestone checks that QEMU can run
	bash scripts/build.sh qemu-m33 >/dev/null && bash scripts/build.sh qemu-m33-stream >/dev/null
	bash scripts/board-test.sh ci-selftest --qemu build/app-qemu-m33 --duration 20 | tail -n 1
}

case "${1:-all}" in
fast) step_fast ;;
twister) step_twister ;;
host) step_host ;;
ml) step_ml ;;
board-selftest) step_board_selftest ;;
all) step_twister; step_host; step_ml; step_board_selftest ;;
*) echo "usage: $0 [fast|twister|host|ml|board-selftest|all]"; exit 2 ;;
esac
