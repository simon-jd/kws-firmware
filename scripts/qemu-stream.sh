#!/usr/bin/env bash
# Stream restart, garbage and a bad CRC on QEMU (tests/board/test_m1_input.py).
#   bash scripts/qemu-stream.sh [build dir]   (default: build/app-qemu-m33-stream)
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
stream="${1:-build/app-qemu-m33-stream}"
# The test skips without the stream image, and pytest counts a skip as success: this wrapper runs only that test.
[ -f "$stream/zephyr/zephyr.elf" ] || { echo "qemu-stream: $stream/zephyr/zephyr.elf not built (bash scripts/build.sh qemu-m33-stream)" >&2; exit 2; }
exec python -m pytest tests/board -p no:cacheprovider -rs --qemu build/app-qemu-m33 --stream-build-dir "$stream" -k test_stream_restart_and_garbage
