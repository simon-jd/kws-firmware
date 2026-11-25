#!/usr/bin/env bash
# Flash the FRDM-MCXN947 through the on-board MCU-Link.
#   bash scripts/flash.sh [-r pyocd|linkserver] [--clip] <build dir>   west flash (sysbuild: MCUboot + signed app)
#   bash scripts/flash.sh [-r pyocd|linkserver] --clip-only               only the known clip -> audio partition
#   bash scripts/flash.sh [-r pyocd|linkserver] --reset                   reset, no programming
# The clip (app/audio/clip.bin, raw int16) lives in the 'audio' partition at 0x194000, outside every image
# slot: flash it once (--clip); images never overwrite it. Log: build/logs/flash.log.
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh

runner=pyocd clip=0 clip_only=0 reset=0 dir=
while [ $# -gt 0 ]; do
  case "$1" in
    -r) runner="$2"; shift ;;
    --clip) clip=1 ;;
    --clip-only) clip_only=1 ;;
    --reset) reset=1 ;;
    *) dir="$1" ;;
  esac
  shift
done

CLIP_ADDR=0x194000
TARGET=mcxn947                    # pyocd target (pack: pyocd pack install mcxn947)
LS_DEVICE=MCXN947:FRDM-MCXN947    # LinkServer device:board
log=build/logs/flash.log
mkdir -p build/logs
: > "$log"

run() { echo "+ $*" >> "$log"; "$@" >> "$log" 2>&1; }

flash_clip() {
  case "$runner" in
    pyocd) run timeout 300 pyocd flash --no-wait -t "$TARGET" --base-address "$CLIP_ADDR" app/audio/clip.bin ;;
    linkserver) run timeout 300 LinkServer flash "$LS_DEVICE" load --addr "$CLIP_ADDR" app/audio/clip.bin ;;
    *) echo "unknown runner $runner"; return 2 ;;
  esac
}

do_reset() {
  case "$runner" in
    pyocd) run timeout 60 pyocd reset --no-wait -t "$TARGET" ;;
    linkserver) run timeout 60 LinkServer flash "$LS_DEVICE" reset ;;
    *) echo "unknown runner $runner"; return 2 ;;
  esac
}

rc=0
if [ "$reset" = 1 ]; then
  do_reset || rc=1
elif [ "$clip_only" = 1 ]; then
  flash_clip || rc=1
else
  [ -n "$dir" ] || { echo "usage: flash.sh [-r runner] [--clip] <build dir> | --clip-only | --reset"; exit 2; }
  if [ "$clip" = 1 ]; then flash_clip || rc=1; fi
  [ "$rc" = 0 ] && { run timeout 600 west flash -d "$dir" -r "$runner" || rc=1; }
fi
if [ "$rc" = 0 ]; then echo "flash OK ($runner)"; else echo "flash FAILED ($runner): tail of $log:"; tail -15 "$log"; fi
exit "$rc"
