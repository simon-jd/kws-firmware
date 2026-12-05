#!/usr/bin/env bash
# Build entry points for kws-firmware. Logs go to build/logs/build-<target>.log; prints a one-line summary.
# Every target builds pristine (-p always): a reused build directory keeps its cached CONF_FILE, so a board conf
# added later would never be merged (app/CMakeLists.txt stops such a build).
# Usage: bash scripts/build.sh <target> [extra west build args...]
#   qemu-m33      app for mps2/an521/cpu0 (Cortex-M33, soft-float: banner + full pipeline functional runs)
#   qemu-m33-stream  stream input on QEMU uart1 (a host pty)
#   frdm-stream   stream input over USB CDC ACM (high-speed USB1 connector)
#   frdm-stream-vcom  stream input over the MCU-Link VCOM console UART at 921600 Bd, shell off (fallback)
#   frdm          app for frdm_mcxn947/mcxn947/cpu0, no bootloader
#   frdm-mcuboot  sysbuild: MCUboot + signed app for frdm_mcxn947/mcxn947/cpu0
#   frdm-mcuboot-next   the same, version from app/upgrade/VERSION.next (the good upgrade, M3)
#   frdm-mcuboot-fault  VERSION.fault (0.1.2) + CONFIG_KWS_SELFTEST_FAULT: signed, boots, fails its self-test (M3 revert)
#   frdm-mcuboot-npu  same signed timer app, compiled KWS model and runtime from NEUTRON_SDK_ROOT (3.3.1)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=env.sh
source "$ROOT/scripts/env.sh"
cd "$ROOT"
t="${1:?target}"; shift || true
KEY="$ROOT/.tools/keys/kws-dev-ecdsa-p256.pem"
log="build/logs/build-$t.log"; mkdir -p build/logs
case "$t" in
  qemu-m33) west build -p always -b mps2/an521/cpu0 -d build/app-qemu-m33 app "$@" > "$log" 2>&1 ;;
  qemu-m33-stream)
    west build -p always -b mps2/an521/cpu0 -d build/app-qemu-m33-stream app -DEXTRA_CONF_FILE="stream.conf;boards/mps2_an521_cpu0_stream.conf" \
      -DEXTRA_DTC_OVERLAY_FILE=boards/mps2_an521_cpu0_stream.overlay "$@" > "$log" 2>&1 ;;
  frdm-stream)
    west build -p always -b frdm_mcxn947/mcxn947/cpu0 -d build/app-frdm-stream app \
      -DEXTRA_CONF_FILE="stream.conf;boards/frdm_mcxn947_mcxn947_cpu0_stream.conf" \
      -DEXTRA_DTC_OVERLAY_FILE=boards/frdm_mcxn947_mcxn947_cpu0_stream_cdc.overlay "$@" > "$log" 2>&1 ;;
  frdm-stream-vcom)
    west build -p always -b frdm_mcxn947/mcxn947/cpu0 -d build/app-frdm-stream-vcom app \
      -DEXTRA_CONF_FILE="stream.conf;stream_vcom.conf" \
      -DEXTRA_DTC_OVERLAY_FILE=boards/frdm_mcxn947_mcxn947_cpu0_stream_vcom.overlay "$@" > "$log" 2>&1 ;;
  frdm)     west build -p always -b frdm_mcxn947/mcxn947/cpu0 -d build/app-frdm app "$@" > "$log" 2>&1 ;;
  frdm-mcuboot-npu)
    : "${NEUTRON_SDK_ROOT:?set NEUTRON_SDK_ROOT to the eIQ Neutron SDK 3.3.1 directory}"
    west build -p always --sysbuild -b frdm_mcxn947/mcxn947/cpu0 -d "build/app-$t" app \
      -DSB_CONFIG_BOOT_SIGNATURE_KEY_FILE="\"$KEY\"" -DEXTRA_CONF_FILE=mcuboot.conf \
      -Dapp_CONFIG_TFLM_NXP_NEUTRON=y "$@" > "$log" 2>&1 ;;
  frdm-mcuboot)
    west build -p always --sysbuild -b frdm_mcxn947/mcxn947/cpu0 -d build/app-frdm-mcuboot app \
      -DSB_CONFIG_BOOT_SIGNATURE_KEY_FILE="\"$KEY\"" -DEXTRA_CONF_FILE=mcuboot.conf "$@" > "$log" 2>&1 ;;
  frdm-mcuboot-next|frdm-mcuboot-fault)
    extra=()
    export KWS_VERSION_FILE="$ROOT/app/upgrade/VERSION.next"
    if [ "$t" = frdm-mcuboot-fault ]; then
      extra=(-Dapp_CONFIG_KWS_SELFTEST_FAULT=y)
      KWS_VERSION_FILE="$ROOT/app/upgrade/VERSION.fault"  # distinct from .next, so a revert is visible
    fi
    west build -p always --sysbuild -b frdm_mcxn947/mcxn947/cpu0 -d "build/app-$t" app \
      -DSB_CONFIG_BOOT_SIGNATURE_KEY_FILE="\"$KEY\"" -DEXTRA_CONF_FILE=mcuboot.conf \
      "${extra[@]}" "$@" > "$log" 2>&1 ;;
  *) echo "unknown target $t" >&2; exit 2 ;;
esac
case "$t" in
  frdm-mcuboot*)
    # MCUboot has to run from the boot partition. app/sysbuild/mcuboot.overlay replaces MCUboot's own app.overlay,
    # which is what normally chooses it; without that MCUboot links into slot 0 and the signed app overwrites it.
    if ! grep -q 'zephyr,code-partition = &boot_partition;' "build/app-$t/mcuboot/zephyr/zephyr.dts"; then
      echo "build $t: MCUboot is not linked into boot_partition (app/sysbuild/mcuboot.overlay)" | tee -a "$log" >&2
      exit 1
    fi ;;
esac
echo "build $t OK ($log)"
