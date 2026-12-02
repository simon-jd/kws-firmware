#!/usr/bin/env bash
# Stream restart, garbage and a bad CRC on QEMU (tests/board/test_m1_input.py).
#   bash scripts/qemu-stream.sh [build dir]   (default: build/app-qemu-m33-stream)
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
exec python -m pytest tests/board -p no:cacheprovider -rs --qemu build/app-qemu-m33 --stream-build-dir "${1:-build/app-qemu-m33-stream}" -k test_stream_restart_and_garbage
