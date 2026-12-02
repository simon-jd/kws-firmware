#!/usr/bin/env bash
# SMP (mcumgr) over the shell on the MCU-Link VCOM, for MCUboot images (scripts/build.sh frdm-mcuboot*).
#   bash scripts/smp.sh state                 image list (slot, version, hash, active/confirmed/pending)
#   bash scripts/smp.sh upgrade <build-dir>   upload <dir>/app/zephyr/zephyr.signed.bin, mark that hash for
#                                             test (never --confirm), check it is pending, then reset.
#                                             The new image confirms itself after its self-test.
#   bash scripts/smp.sh reset
#   bash scripts/smp.sh upload <build-dir>    only the upload step of upgrade (no state write, no reset)
#   bash scripts/smp.sh test <build-dir>      only the test step: mark for test, check it is pending (no reset)
#   bash scripts/smp.sh erase                 erase slot 1 (image erase 1)
# Port: $KWS_PORT, or the first MCU-Link VCOM from scripts/lib/vcom.sh (any letter case).
# smpmgr: $KWS_SMPMGR, or smpmgr on PATH; the upload: scripts/smp_upload.py. Log: build/logs/smp.log.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
. scripts/lib/vcom.sh
mkdir -p build/logs
log=build/logs/smp.log
py="$KWS_ROOT/.venv/bin/python"

# Hash TLV of the signed image (what image state-write takes). Exit if the file has none.
image_hash() {
  "$py" - "$1" <<'PY'
import sys
from smpclient.mcuboot import ImageInfo
from smpmgr.image_management import get_image_hash_tlv

try:
    info = ImageInfo.load_file(sys.argv[1])
except Exception as exc:
    sys.stderr.write(f"smp: {sys.argv[1]}: {exc}\n")
    raise SystemExit(1)
tlv = get_image_hash_tlv(info)
if tlv is None:
    sys.stderr.write(f"smp: {sys.argv[1]} has no image hash TLV\n")
    raise SystemExit(1)
print(tlv.value.hex())
PY
}

# Pending only when the ImageState block for this hash says pending=True.
# The field order and the optional image field are not part of the check, nor is rich's layout:
# ANSI colours are dropped, and a hash folded across lines inside its quotes is joined again.
image_is_pending() {
  KWS_IMAGE_HASH="$1" KWS_IMAGE_STATE="$2" "$py" - <<'PY'
import os
import re
import sys

want = os.environ["KWS_IMAGE_HASH"]
text = re.sub(r"\x1b\[[0-9;]*m", "", os.environ["KWS_IMAGE_STATE"])
pending = None
for block in text.split("ImageState(")[1:]:
    found = re.search(r"hash=HashBytes\(([^)]*)\)", block)
    digits = re.sub(r"[\s']", "", found.group(1)) if found else ""
    if not re.fullmatch(r"[0-9A-Fa-f]+", digits) or digits.lower() != want.lower():
        continue
    flag = re.search(r"pending=(True|False)", block)
    pending = flag.group(1) if flag else "False"
    break
if pending != "True":
    sys.stderr.write(f"smp: uploaded image {want} is not pending; state-read said:\n{text}\n")
    raise SystemExit(1)
PY
}

port="${KWS_PORT:-}"
if [ -z "$port" ]; then
  port=$(kws_vcom_port)
fi
[ -n "$port" ] || { echo "smp: no MCU-Link VCOM in /dev/serial/by-id (set KWS_PORT)" >&2; exit 2; }
smp=("${KWS_SMPMGR:-smpmgr}" --port "$port" --baudrate "${KWS_BAUD:-115200}" --timeout 10 --logfile "$log")

signed_image() {
  img="${1:?build dir}/app/zephyr/zephyr.signed.bin"
  [ -f "$img" ] || { echo "smp: $img missing (bash scripts/build.sh frdm-mcuboot-next)" >&2; exit 2; }
}

# The upload is scripts/smp_upload.py, not smpmgr's: it resends a request that gets no reply (some do while the
# application prints on the same UART). $KWS_SMP_UPLOAD replaces it (the host tests).
uploader=("$py" scripts/smp_upload.py)
[ -n "${KWS_SMP_UPLOAD:-}" ] && uploader=("$KWS_SMP_UPLOAD")
upload() {
  echo "smp: upload $img"
  # Keep the uploader in the calling process group so a harness timeout also releases the serial port.
  timeout --foreground 900 "${uploader[@]}" --port "$port" --baudrate "${KWS_BAUD:-115200}" --timeout 2 --logfile "$log" "$img"
}

mark_for_test() {
  local img_hash state
  img_hash=$(image_hash "$img") || exit $?
  echo "smp: state-write $img_hash"
  # Test, not confirm: the image confirms itself after its self-test.
  "${smp[@]}" image state-write "$img_hash"
  echo "smp: state-read"
  # smpmgr exits 0 when the device rejects the state write, so the read is the check.
  # It prints with rich, which folds to the terminal width (COLUMNS) and colours under FORCE_COLOR
  # even into a pipe: one wide line per image, no colour.
  state=$(env -u FORCE_COLOR -u CLICOLOR_FORCE COLUMNS=1000 NO_COLOR=1 TERM=dumb "${smp[@]}" image state-read)
  image_is_pending "$img_hash" "$state"
}

case "${1:-}" in
  state) env -u FORCE_COLOR -u CLICOLOR_FORCE COLUMNS=1000 NO_COLOR=1 TERM=dumb "${smp[@]}" image state-read ;;
  upgrade)
    signed_image "${2:-}"
    image_hash "$img" > /dev/null || exit $?   # before the upload: an image with no hash cannot be marked
    upload
    mark_for_test
    echo "smp: reset"
    "${smp[@]}" os reset
    ;;
  upload) signed_image "${2:-}"; upload ;;
  test) signed_image "${2:-}"; mark_for_test ;;
  erase) "${smp[@]}" image erase 1 ;;
  reset) "${smp[@]}" os reset ;;
  *) sed -n 2,12p "$0"; exit 2 ;;
esac
