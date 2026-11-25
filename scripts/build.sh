#!/usr/bin/env bash
# Build entry points for kws-firmware. Logs go to build/logs/build-<target>.log; prints a one-line summary.
# Usage: bash scripts/build.sh <target> [extra west build args...]
#   qemu          app for qemu_cortex_m3 (skeleton / banner)
#   qemu-m33      app for mps2/an521/cpu0 (Cortex-M33 + FPU: full pipeline functional runs)
#   frdm          app for frdm_mcxn947/mcxn947/cpu0, no bootloader
#   frdm-mcuboot  sysbuild: MCUboot + signed app for frdm_mcxn947/mcxn947/cpu0
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=env.sh
source "$ROOT/scripts/env.sh"
cd "$ROOT"
t="${1:?target}"; shift || true
KEY="$ROOT/.tools/keys/kws-dev-ecdsa-p256.pem"
log="build/logs/build-$t.log"; mkdir -p build/logs
case "$t" in
  qemu)     west build -p auto -b qemu_cortex_m3 -d build/app-qemu app "$@" > "$log" 2>&1 ;;
  qemu-m33) west build -p auto -b mps2/an521/cpu0 -d build/app-qemu-m33 app "$@" > "$log" 2>&1 ;;
  frdm)     west build -p auto -b frdm_mcxn947/mcxn947/cpu0 -d build/app-frdm app "$@" > "$log" 2>&1 ;;
  frdm-mcuboot)
    west build -p auto --sysbuild -b frdm_mcxn947/mcxn947/cpu0 -d build/app-frdm-mcuboot app \
      -DSB_CONFIG_BOOT_SIGNATURE_KEY_FILE="\"$KEY\"" -DEXTRA_CONF_FILE=mcuboot.conf "$@" > "$log" 2>&1 ;;
  *) echo "unknown target $t" >&2; exit 2 ;;
esac
echo "build $t OK ($log)"
