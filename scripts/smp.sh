#!/usr/bin/env bash
# SMP (mcumgr) over the shell on the MCU-Link VCOM, for MCUboot images (scripts/build.sh frdm-mcuboot*).
#   bash scripts/smp.sh state                 image list (slot, version, hash, active/confirmed/pending)
#   bash scripts/smp.sh upgrade <build-dir>   upload <dir>/app/zephyr/zephyr.signed.bin (image 0 -> its secondary slot), mark it
#                                             for test, reset; the new image must confirm itself (self-test)
#   bash scripts/smp.sh reset
# Port: $KWS_PORT or the first /dev/serial/by-id/*MCU-Link*-if0*. Log: build/logs/smp.log.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
mkdir -p build/logs
log=build/logs/smp.log

port="${KWS_PORT:-}"
if [ -z "$port" ]; then
  port=$(ls /dev/serial/by-id/*MCU-Link*-if0[0-9]* 2>/dev/null | head -1 || true)
fi
[ -n "$port" ] || { echo "smp: no MCU-Link VCOM in /dev/serial/by-id (set KWS_PORT)" >&2; exit 2; }
smp=(smpmgr --port "$port" --baudrate "${KWS_BAUD:-115200}" --timeout 10 --logfile "$log")

case "${1:-}" in
  state) "${smp[@]}" image state-read ;;
  upgrade)
    img="${2:?build dir}/app/zephyr/zephyr.signed.bin"
    [ -f "$img" ] || { echo "smp: $img missing (bash scripts/build.sh frdm-mcuboot-next)" >&2; exit 2; }
    timeout 600 "${smp[@]}" upgrade "$img" ;;
  reset) "${smp[@]}" os reset ;;
  *) sed -n 2,7p "$0"; exit 2 ;;
esac
