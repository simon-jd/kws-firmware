#!/usr/bin/env bash
# Idempotent workspace + toolchain setup for kws-firmware. No sudo. Inside the repo:
#   .venv/            Python 3.12 venv: the host tools of pyproject.toml (west, pyocd, pytest, pyserial, smpmgr) and
#                     Zephyr's and MCUboot's requirements, all installed with -c host-constraints.txt
#   .tools/zephyr-sdk-<ver>/   Zephyr SDK (minimal + arm-zephyr-eabi + host tools), checksum-verified
#   external/         west projects (manifest/west.yml)
# Outside the repo (tool defaults): uv's Python and cache (~/.local/share/uv, ~/.cache/uv), the SDK's CMake package
# registration (~/.cmake/packages/Zephyr-sdk; optional, scripts/env.sh sets ZEPHYR_SDK_INSTALL_DIR), and pyocd's
# CMSIS packs (~/.local/share/cmsis-pack-manager).
# Usage: bash scripts/setup-tools.sh [sdk|venv|west|blobs|pack|all]   (default all)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
SDK_VER=1.0.1
SDK_URL="https://github.com/zephyrproject-rtos/sdk-ng/releases/download/v${SDK_VER}"
SDK_DIR="$ROOT/.tools/zephyr-sdk-${SDK_VER}"
PACK="NXP.MCXN947_DFP"            # pyocd target pack for mcxn947 (docs/versions.md)
PACK_VER=26.09.00
DL="$ROOT/.tools/dl"
# sha256 of the SDK release assets, kept here (docs/versions.md) rather than trusted from the release's sha256.sum
SDK_SUMS="ca9bc0ff66fafca1dac9d592a36d953cf16d096a9d09b1c0357f021cf9f6a7eb  zephyr-sdk-${SDK_VER}_linux-x86_64_minimal.tar.xz
21b85981cb5a1818d9bc53d82af80f208946ec038b982ff1907287572ed3a634  toolchain_gnu_linux-x86_64_arm-zephyr-eabi.tar.xz
4d90f2d9a42802bc76bfaacd2bb52e6c30a046a425148e1ed1a7311cb66bde60  hosttools_linux-x86_64.tar.xz"
what="${1:-all}"

fetch() {  # fetch <asset>
  local f="$1"
  if [ ! -f "$DL/$f" ]; then curl -fL --retry 3 -o "$DL/$f.part" "$SDK_URL/$f" && mv "$DL/$f.part" "$DL/$f"; fi
  (cd "$DL" && grep " $f\$" <<<"$SDK_SUMS" | sha256sum -c --quiet -) || { echo "checksum FAILED for $f" >&2; exit 1; }
}

do_sdk() {
  mkdir -p "$DL"
  fetch "zephyr-sdk-${SDK_VER}_linux-x86_64_minimal.tar.xz"
  fetch "toolchain_gnu_linux-x86_64_arm-zephyr-eabi.tar.xz"
  fetch "hosttools_linux-x86_64.tar.xz"
  if [ ! -d "$SDK_DIR" ]; then
    # Extract beside it and move into place, so an interrupted extraction never leaves a partial $SDK_DIR.
    local tmp="$ROOT/.tools/.sdk-extract"
    rm -rf "$tmp" && mkdir -p "$tmp"
    tar -xf "$DL/zephyr-sdk-${SDK_VER}_linux-x86_64_minimal.tar.xz" -C "$tmp"
    mv "$tmp/zephyr-sdk-${SDK_VER}" "$SDK_DIR" && rmdir "$tmp"
  fi
  if [ ! -e "$SDK_DIR/.kws-arm-done" ]; then
    mkdir -p "$SDK_DIR/gnu"
    tar -xf "$DL/toolchain_gnu_linux-x86_64_arm-zephyr-eabi.tar.xz" -C "$SDK_DIR/gnu"
    touch "$SDK_DIR/.kws-arm-done"
  fi
  if [ ! -e "$SDK_DIR/.kws-host-done" ]; then
    tar -xf "$DL/hosttools_linux-x86_64.tar.xz" -C "$SDK_DIR"
    touch "$SDK_DIR/.kws-host-done"
  fi
  # Register the SDK CMake package (writes ~/.cmake/packages/Zephyr-sdk; no sudo).
  (cd "$SDK_DIR" && ./setup.sh -h -c) || echo "setup.sh -c failed; ZEPHYR_SDK_INSTALL_DIR from scripts/env.sh still works"
}

do_venv() {
  [ -x .venv/bin/python ] || uv venv --python 3.12 .venv
  uv pip install --python .venv/bin/python -c host-constraints.txt -r pyproject.toml
}

do_west() {
  [ -d .west ] || .venv/bin/west init -l manifest
  .venv/bin/west update --narrow -o=--depth=1 || .venv/bin/west update
  for r in requirements-base.txt requirements-build-test.txt requirements-run-test.txt; do
    uv pip install --python .venv/bin/python -c host-constraints.txt -r "external/zephyr/scripts/$r"
  done
  uv pip install --python .venv/bin/python -c host-constraints.txt -r external/bootloader/mcuboot/scripts/requirements.txt
  .venv/bin/west zephyr-export
  # Development signing key for MCUboot images (git-ignored; its public-key hash is recorded in docs/versions.md).
  mkdir -p .tools/keys
  [ -f .tools/keys/kws-dev-ecdsa-p256.pem ] || .venv/bin/python external/bootloader/mcuboot/scripts/imgtool.py keygen -k .tools/keys/kws-dev-ecdsa-p256.pem -t ecdsa-p256
}

do_blobs() {
  # Only the MCXN Neutron blobs (BSD-3, no click-through licence); other hal_nxp blobs are not needed.
  .venv/bin/west blobs fetch hal_nxp -l "neutron/mcxn/.*"
}

do_pack() {
  # pyocd's MCXN947 target pack. `pack install` takes the newest release from the index, so check it against the
  # recorded version and warn on a difference (flashing may still work; record the new version if it does).
  if ! .venv/bin/pyocd pack show | grep -Eq "^ *$PACK +$PACK_VER *\$"; then
    .venv/bin/pyocd pack install mcxn947
  fi
  .venv/bin/pyocd pack show | grep -E "^ *$PACK " || { echo "$PACK not installed" >&2; exit 1; }
  .venv/bin/pyocd pack show | grep -Eq "^ *$PACK +$PACK_VER *\$" ||
    echo "WARNING: $PACK differs from the recorded $PACK_VER (docs/versions.md)" >&2
}

case "$what" in
  sdk) do_sdk ;; venv) do_venv ;; west) do_west ;; blobs) do_blobs ;; pack) do_pack ;;
  all) do_sdk; do_venv; do_west; do_blobs; do_pack ;;
  *) echo "unknown step $what" >&2; exit 2 ;;
esac
echo "setup-tools: $what done"
