#!/usr/bin/env bash
# Run an ML command on the shared RTX 4090 under its lock, logging to build/logs/<name>.log.
#   bash scripts/gpu.sh <logname> <python -m args...>
# e.g. bash scripts/gpu.sh t5-train kws.train --epochs 40
#      bash scripts/gpu.sh t5-pytest pytest -q tests
set -euo pipefail
cd "$(dirname "$0")/.."
name=$1; shift
mkdir -p build/logs
log=build/logs/$name.log
set +e
flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m "$@" > "$log" 2>&1
rc=$?
set -e
echo "[$name] exit $rc, log $log"
tail -n 4 "$log"
exit $rc
