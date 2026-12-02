#!/usr/bin/env bash
# Is the FRDM-MCXN947 (MCU-Link, USB VID 1fc9) attached and usable without root?
#   bash scripts/board-detect.sh        exit 0 ready, 2 absent, 3 present but blocked (permissions/probe)
# Prints BOARD / VCOM / STREAM / PROBE lines; when blocked, the exact udev rule to install.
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

blocked=0
# USB device nodes of every NXP device must be writable for pyocd/LinkServer (CMSIS-DAP over HID/bulk).
while read -r bus dev; do
  node="/dev/bus/usb/$bus/$dev"
  if [ -w "$node" ]; then echo "USB: $node writable"; else echo "USB: $node NOT writable"; blocked=1; fi
done < <(echo "$usb" | sed -E 's/^Bus ([0-9]+) Device ([0-9]+):.*/\1 \2/')

vcom_path=$(kws_vcom_port)
if [ -n "$vcom_path" ]; then
  vcom=${vcom_path##*/}
  tty=$(readlink -f "$vcom_path")
  if [ -r "$tty" ] && [ -w "$tty" ]; then echo "VCOM: $tty ($vcom)"; else echo "VCOM: $tty NOT accessible (plugdev group, udev rule below?)"; blocked=1; fi
else
  echo "VCOM: none in /dev/serial/by-id (MCU-Link firmware without VCOM?)"
fi
stream=$(ls /dev/serial/by-id/ 2>/dev/null | grep -i 'kws-firmware_stream' | head -1)
[ -n "$stream" ] && echo "STREAM: $(readlink -f "/dev/serial/by-id/$stream") ($stream)"

pyocd_bin=${KWS_PYOCD:-pyocd}   # as in flash.sh
if probes=$(timeout 30 "$pyocd_bin" list 2>&1); then  # list does not wait for a probe (and has no --no-wait)
  echo "PROBE: $(echo "$probes" | grep -i -E 'mcu-link|cmsis-dap' | head -1 | sed 's/^ *//')"
  echo "$probes" | grep -qi -E 'mcu-link|cmsis-dap' || { echo "PROBE: pyocd sees no probe"; blocked=1; }
else
  echo "PROBE: pyocd list failed: $(echo "$probes" | tail -1)"; blocked=1
fi

if [ "$blocked" = 1 ]; then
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
echo "READY"
