#!/usr/bin/env bash
# Is the FRDM-MCXN947 (MCU-Link, USB VID 1fc9) attached and usable without root?
#   bash scripts/board-detect.sh        exit 0 ready, 2 absent, 3 present but blocked (permissions/probe)
# Prints the udev rule for inaccessible nodes and probe diagnostics for connection or command failures.
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
. scripts/lib/vcom.sh

usb=$(lsusb -d 1fc9: 2>/dev/null)
if [ -z "$usb" ]; then
  echo "BOARD: absent (lsusb -d 1fc9: is empty)"
  exit 2
fi
echo "BOARD: present"
echo "$usb" | sed 's/^/  /'

permission_blocked=0
hint=""
connection_hint="Check the MCU-Link USB connection and the kernel USB log (journalctl -k), then retry."
# pyocd/LinkServer need read and write access to the USB nodes.
while read -r bus dev; do
  node="/dev/bus/usb/$bus/$dev"
  if ! [ -e "$node" ]; then
    echo "USB: $node missing after lsusb"
    hint=$connection_hint
  elif ! [ -w "$node" ]; then
    echo "USB: $node NOT writable"
    permission_blocked=1
  elif ! [ -r "$node" ]; then
    echo "USB: $node NOT readable"
    permission_blocked=1
  else
    echo "USB: $node writable"
  fi
done < <(echo "$usb" | sed -E 's/^Bus ([0-9]+) Device ([0-9]+):.*/\1 \2/')

vcom_path=$(kws_vcom_port)
if [ -n "$vcom_path" ]; then
  vcom=${vcom_path##*/}
  tty=$(readlink -f "$vcom_path")
  if ! [ -e "$tty" ]; then
    echo "VCOM: ${tty:-$vcom_path} missing"
    hint=$connection_hint
  elif [ -r "$tty" ] && [ -w "$tty" ]; then
    echo "VCOM: $tty ($vcom)"
  else
    echo "VCOM: $tty NOT accessible (plugdev group, udev rule below?)"
    permission_blocked=1
  fi
else
  echo "VCOM: none in /dev/serial/by-id (MCU-Link firmware without VCOM?)"
fi
stream=$(ls /dev/serial/by-id/ 2>/dev/null | grep -i 'kws-firmware_stream' | head -1)
[ -n "$stream" ] && echo "STREAM: $(readlink -f "/dev/serial/by-id/$stream") ($stream)"

pyocd_bin=${KWS_PYOCD:-pyocd}   # as in flash.sh
if probes=$(timeout 30 "$pyocd_bin" list 2>&1); then  # list does not wait for a probe (and has no --no-wait)
  # Only a numbered row in the probe table identifies a probe. Errors can also mention CMSIS-DAP.
  probe=$(awk '
    $1 == "#" && $2 == "Probe/Board" { table = 1 }
    table && $1 ~ /^[0-9]+$/ && tolower($0) ~ /mcu-link|cmsis-dap/ { sub(/^[[:space:]]*/, ""); print; exit }
  ' <<< "$probes")
  if [ -n "$probe" ]; then
    echo "PROBE: $probe"
  else
    echo "PROBE: pyocd sees no probe"
    [ -z "$probes" ] || sed 's/^/  /' <<< "$probes"
    hint=$connection_hint
  fi
else
  rc=$?
  echo "PROBE: pyocd list failed (exit $rc)"
  [ -z "$probes" ] || sed 's/^/  /' <<< "$probes"
  if [ "$rc" = 124 ]; then
    hint="pyocd list timed out after 30 seconds. $connection_hint"
  else
    hint="Check the pyocd installation and USB backend, then retry: $(printf '%q' "$pyocd_bin") list"
  fi
fi

if [ "$permission_blocked" = 1 ]; then
  # The rule installed on the build host (/etc/udev/rules.d/50-nxp-mcu-link.rules): USB, hidraw and VCOM all plugdev.
  cat <<'EOF'
BLOCKED: install this udev rule (needs root), then unplug/replug the board:
  echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="1fc9", MODE="0660", GROUP="plugdev", TAG+="uaccess"
KERNEL=="hidraw*", ATTRS{idVendor}=="1fc9", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="tty", ATTRS{idVendor}=="1fc9", MODE="0660", GROUP="plugdev", TAG+="uaccess"' | sudo tee /etc/udev/rules.d/50-nxp-mcu-link.rules
  sudo udevadm control --reload-rules && sudo udevadm trigger
EOF
  if id -nG | tr ' ' '\n' | grep -qx plugdev; then
    echo "  ($USER is already in plugdev: no group change and no new login needed)"
  else
    echo '  sudo usermod -aG plugdev "$USER"   # then log out and back in (a new group applies to new logins)'
  fi
  exit 3
fi
if [ -n "$hint" ]; then
  echo "BLOCKED: $hint"
  exit 3
fi
echo "READY"
