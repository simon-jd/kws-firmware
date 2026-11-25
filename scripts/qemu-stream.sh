#!/usr/bin/env bash
# Stream input path end to end on QEMU: see scripts/qemu_stream.py.
#   bash scripts/qemu-stream.sh [build dir]   (default: build/app-qemu-m33-stream)
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
exec python scripts/qemu_stream.py "$@"
