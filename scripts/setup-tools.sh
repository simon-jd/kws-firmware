#!/usr/bin/env bash
# Idempotent workspace + toolchain setup for kws-firmware. No sudo. Everything lands inside the repo:
#   .venv/            Python 3.12 venv: west, Zephyr requirements, pyocd, pytest, pyserial, smpmgr
#   .tools/zephyr-sdk-<ver>/   Zephyr SDK (minimal + arm-zephyr-eabi + host tools), checksum-verified
#   external/         west projects (manifest/west.yml)
# Usage: bash scripts/setup-tools.sh [sdk|venv|west|blobs|all]   (default all)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
SDK_VER=1.0.1
SDK_URL="https://github.com/zephyrproject-rtos/sdk-ng/releases/download/v${SDK_VER}"
SDK_DIR="$ROOT/.tools/zephyr-sdk-${SDK_VER}"
DL="$ROOT/.tools/dl"
what="${1:-all}"

fetch() {  # fetch <asset>
  local f="$1"
  if [ ! -f "$DL/$f" ]; then curl -fL --retry 3 -o "$DL/$f.part" "$SDK_URL/$f" && mv "$DL/$f.part" "$DL/$f"; fi
  (cd "$DL" && grep " $f\$" sha256.sum | sha256sum -c --quiet -) || { echo "checksum FAILED for $f" >&2; exit 1; }
}

do_sdk() {
  mkdir -p "$DL"
  [ -f "$DL/sha256.sum" ] || curl -fL --retry 3 -o "$DL/sha256.sum" "$SDK_URL/sha256.sum"
  fetch "zephyr-sdk-${SDK_VER}_linux-x86_64_minimal.tar.xz"
  fetch "toolchain_gnu_linux-x86_64_arm-zephyr-eabi.tar.xz"
  fetch "hosttools_linux-x86_64.tar.xz"
  if [ ! -d "$SDK_DIR" ]; then
    tar -xf "$DL/zephyr-sdk-${SDK_VER}_linux-x86_64_minimal.tar.xz" -C "$ROOT/.tools"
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
  uv pip install --python .venv/bin/python west pyocd pytest pyserial smpmgr
}

do_west() {
  [ -d .west ] || .venv/bin/west init -l manifest
  .venv/bin/west update --narrow -o=--depth=1 || .venv/bin/west update
  for r in requirements-base.txt requirements-build-test.txt requirements-run-test.txt; do
    uv pip install --python .venv/bin/python -r "external/zephyr/scripts/$r"
  done
  uv pip install --python .venv/bin/python -r external/bootloader/mcuboot/scripts/requirements.txt
  .venv/bin/west zephyr-export
  # Development signing key for MCUboot images (git-ignored; its public-key hash is recorded in docs/versions.md).
  mkdir -p .tools/keys
  [ -f .tools/keys/kws-dev-ecdsa-p256.pem ] || .venv/bin/python external/bootloader/mcuboot/scripts/imgtool.py keygen -k .tools/keys/kws-dev-ecdsa-p256.pem -t ecdsa-p256
}

do_blobs() {
  # Only the MCXN Neutron blobs (BSD-3, no click-through licence); other hal_nxp blobs are not needed.
  .venv/bin/west blobs fetch hal_nxp -l "neutron/mcxn/.*"
}

case "$what" in
  sdk) do_sdk ;; venv) do_venv ;; west) do_west ;; blobs) do_blobs ;;
  all) do_sdk; do_venv; do_west; do_blobs ;;
  *) echo "unknown step $what" >&2; exit 2 ;;
esac
echo "setup-tools: $what done"
