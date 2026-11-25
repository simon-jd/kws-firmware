#!/usr/bin/env bash
# Reference builds for frdm_mcxn947/mcxn947/cpu0 (Task 7): upstream samples that de-risk NPU, MCUboot and USB.
#   bash scripts/build-refs.sh [neutron|mcuboot|cdc|all]   (default: all)
# Logs: build/logs/ref-<name>.log; output dirs build/ref-<name>; prints image sizes.
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
mkdir -p build/logs
B=frdm_mcxn947/mcxn947/cpu0
S="$ZEPHYR_BASE/samples"
rc=0

size_of() { stat -c %s "$1" 2>/dev/null || echo missing; }

ref() { # name, then west build args
	local name="$1"
	shift
	local log="build/logs/ref-$name.log"
	if west build -p auto -b "$B" -d "build/ref-$name" "$@" >"$log" 2>&1; then
		echo "ref $name OK ($log)"
		grep -a -E '^ +(FLASH|RAM):' "$log" | sed 's/^ */  /'
	else
		echo "ref $name FAILED ($log)"
		grep -a -E 'error|Error|ERROR' "$log" | head -n 5 | cut -c1-200
		rc=1
	fi
}

what="${1:-all}"
case "$what" in neutron | all)
	# NPU inference sample: needs the hal_nxp Neutron blobs (west blobs fetch hal_nxp).
	ref neutron "$S/boards/nxp/tflm_neutron"
	;;
esac
case "$what" in mcuboot | all)
	ref mcuboot --sysbuild "$S/sysbuild/with_mcuboot"
	echo "  mcuboot.bin $(size_of build/ref-mcuboot/mcuboot/zephyr/zephyr.bin) B," \
		"app signed $(size_of build/ref-mcuboot/with_mcuboot/zephyr/zephyr.signed.bin) B"
	;;
esac
case "$what" in cdc | all)
	ref cdc "$S/subsys/usb/cdc_acm"
	;;
esac
exit $rc
