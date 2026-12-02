#!/usr/bin/env bash
# MCU-Link VCOM lookup shared by scripts/smp.sh and scripts/board-detect.sh.
# kws_vcom_port [by-id-dir] prints the first matching entry in shell glob order
# (default directory /dev/serial/by-id), or nothing when there is no match.
# A name matches when it contains "mcu-link" in any letter case and, after that,
# a USB interface suffix: "-if" followed by digits (so "-if02" matches). The CDC
# ACM stream entry has no "mcu-link", so it never matches.
set -uo pipefail

kws_vcom_port() {
  local dir="${1:-/dev/serial/by-id}"
  local path name
  [ -d "$dir" ] || return 0
  for path in "$dir"/*; do
    [ -e "$path" ] || [ -L "$path" ] || continue
    name="${path##*/}"
    # Fold the whole name so the suffix check sees the same letters as "mcu-link".
    if [[ "${name,,}" =~ mcu-link.*-if[0-9]+ ]]; then
      printf '%s\n' "$path"
      return 0
    fi
  done
  return 0
}
