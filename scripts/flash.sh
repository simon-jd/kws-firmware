#!/usr/bin/env bash
# Flash the FRDM-MCXN947 through the on-board MCU-Link.
#   bash scripts/flash.sh [-r pyocd|linkserver] [--clip] [--no-rebuild] <build dir>   west flash (sysbuild: MCUboot + signed app)
#   bash scripts/flash.sh [-r pyocd|linkserver] --clip-only [build dir]  only the known clip -> audio partition
#   bash scripts/flash.sh [-r pyocd|linkserver] --reset                   reset, no programming
# The clip (app/audio/clip.bin, raw int16) lives in the 'audio' partition. --clip and --clip-only take its
# address from that build's zephyr.dts (scripts/lib/clip_addr.sh). --clip-only defaults to build/app-frdm-mcuboot.
# Images never overwrite the clip. Log: build/logs/flash.log, or $KWS_FLASH_LOG (the host tests use their own).
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
. scripts/lib/clip_addr.sh

runner=pyocd clip=0 clip_only=0 reset=0 rebuild=1 dir=
while [ $# -gt 0 ]; do
  case "$1" in
    -r) runner="$2"; shift ;;
    --clip) clip=1 ;;
    --clip-only) clip_only=1 ;;
    --reset) reset=1 ;;
    --no-rebuild) rebuild=0 ;;
    *) dir="$1" ;;
  esac
  shift
done

# KWS_PYOCD / KWS_WEST select the programmer commands (defaults: pyocd, west).
pyocd_bin=${KWS_PYOCD:-pyocd}
west_bin=${KWS_WEST:-west}
TARGET=mcxn947                    # pyocd target (pack: pyocd pack install mcxn947)
LS_DEVICE=MCXN947:FRDM-MCXN947    # LinkServer device:board
# Between sessions the board runs a Zephyr image (MCUboot, then the app). pyocd's default connect halts it wherever it
# is, and the flash algorithm then times out in its init. A hardware reset (nRESET through the probe) before
# programming stops the core early in MCUboot, where programming works. Used for every pyocd programming call.
PYOCD_PROG_OPTS=(-Oreset_type=hardware -Oload.pre_reset=hardware)
DEFAULT_CLIP_BUILD=build/app-frdm-mcuboot
log=${KWS_FLASH_LOG:-build/logs/flash.log}
mkdir -p "$(dirname "$log")"
: > "$log"

run() { echo "+ $*" >> "$log"; "$@" >> "$log" 2>&1; }

# Even after the hardware reset, pyocd's flash algorithm sometimes never returns from its init (most likely the halt
# lands too late in MCUboot's start-up; not confirmed). docs/results/m0.md: 4 of 20 programming calls in an 8-cycle
# series, 1 of 5 in a sample run, two flashes that needed 3 calls (2 timeouts) and one that timed out on all 3. That
# error, and only that one, repeats the programming call, at most PROG_TRIES calls in all.
PROG_TRIES=3
run_prog() {
  local i mark
  for i in $(seq 1 "$PROG_TRIES"); do
    mark=$(wc -l < "$log")
    run "$@" && return 0
    tail -n +"$((mark + 1))" "$log" | grep -q 'flash init timed out' || return 1
    [ "$i" -lt "$PROG_TRIES" ] && echo "# flash init timed out: call $((i + 1)) of $PROG_TRIES" >> "$log"
  done
  return 1
}

flash_clip() {
  local addr
  if ! addr=$(kws_clip_addr "$dir" 2>>"$log"); then
    [ -s "$log" ] && tail -n 1 "$log" >&2
    return 1
  fi
  addr=${addr//[[:space:]]/}
  case "$addr" in
    0x[0-9a-fA-F]*) ;;
    *) echo "clip address: '$addr' is not a hex flash address" >>"$log"
       echo "clip address: '$addr' is not a hex flash address" >&2
       return 1 ;;
  esac
  case "$runner" in
    pyocd) run_prog timeout 300 "$pyocd_bin" flash --no-wait -t "$TARGET" "${PYOCD_PROG_OPTS[@]}" --base-address "$addr" app/audio/clip.bin ;;
    linkserver) run timeout 300 LinkServer flash "$LS_DEVICE" load --addr "$addr" app/audio/clip.bin ;;
    *) echo "unknown runner $runner"; return 2 ;;
  esac
}

do_reset() {
  case "$runner" in
    pyocd) run timeout 60 "$pyocd_bin" reset --no-wait -t "$TARGET" ;;
    linkserver) run timeout 60 LinkServer flash "$LS_DEVICE" reset ;;
    *) echo "unknown runner $runner"; return 2 ;;
  esac
}

if [ "$clip_only" = 1 ] && [ -z "$dir" ]; then
  dir=$DEFAULT_CLIP_BUILD
fi

rc=0
if [ "$reset" = 1 ]; then
  do_reset || rc=1
elif [ "$clip_only" = 1 ]; then
  flash_clip || rc=1
else
  [ -n "$dir" ] || { echo "usage: flash.sh [-r runner] [--clip] [--no-rebuild] <build dir> | --clip-only [build dir] | --reset"; exit 2; }
  if [ "$clip" = 1 ]; then flash_clip || rc=1; fi
  west_opts=()
  [ "$rebuild" = 0 ] && west_opts+=(--no-rebuild)
  [ "$runner" = pyocd ] && for o in "${PYOCD_PROG_OPTS[@]}"; do west_opts+=("--flash-opt=$o"); done
  prog=run
  [ "$runner" = pyocd ] && prog=run_prog
  [ "$rc" = 0 ] && { $prog timeout 600 "$west_bin" flash -d "$dir" -r "$runner" "${west_opts[@]}" || rc=1; }
fi
if [ "$rc" = 0 ]; then echo "flash OK ($runner)"; else echo "flash FAILED ($runner): tail of $log:"; tail -15 "$log"; fi
exit "$rc"
