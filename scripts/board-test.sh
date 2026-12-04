#!/usr/bin/env bash
# Board milestone tests (tests/board). Log: build/logs/board-<name>.log; prints the pytest summary.
#   bash scripts/board-test.sh <name> [pytest args]
#   bash scripts/board-test.sh m0 -m m0 --build-dir build/app-frdm-mcuboot
#   bash scripts/board-test.sh selftest --qemu build/app-qemu-m33 --duration 20     (no board)
# Pytest exits 0 when every collected test was skipped or deselected, also with -q
# or --color=yes. That run exits 5. A zero status with no recognised footer exits 5.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
. scripts/env.sh

# Keep a non-zero pytest status. When it is 0, strip ANSI and read the last summary
# (the '=' footer, or the -q line "<counts> in <seconds>s"). No passed test, or no
# summary at all, prints one line and returns 5 (pytest's "no tests collected" status).
kws_board_test_rc() {
  local out rc
  out=$(PYTHONPATH="${KWS_ROOT}/host${PYTHONPATH:+:$PYTHONPATH}" \
    python -m kwshost.board_test "$1" "$2")
  rc=$?
  if [ -n "$out" ]; then
    printf '%s\n' "$out"
  fi
  return "$rc"
}

if [ "${BASH_SOURCE[0]}" != "$0" ]; then
  return 0
fi

name="${1:?name}"; shift
log="build/logs/board-$name.log"
mkdir -p build/logs
python -m pytest tests/board -p no:cacheprovider -rs "$@" > "$log" 2>&1
rc=$?
grep -E "^(FAILED|ERROR|SKIPPED)|passed|failed|error" "$log" | tail -15
if [ "$rc" -eq 0 ]; then
  kws_board_test_rc "$rc" "$log"
  rc=$?
fi
exit "$rc"
