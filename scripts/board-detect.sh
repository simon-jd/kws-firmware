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

vcom_serial=""
vcom_by_id=""
vcom_path=$(kws_vcom_port)
if [ -n "$vcom_path" ]; then
  vcom=${vcom_path##*/}
  tty=$(readlink -f "$vcom_path")
  if ! [ -e "$tty" ]; then
    echo "VCOM: ${tty:-$vcom_path} missing"
    hint=$connection_hint
  elif [ -r "$tty" ] && [ -w "$tty" ]; then
    echo "VCOM: $tty ($vcom)"
    vcom_serial=$(udevadm info --query=property --name="$tty" 2>/dev/null | sed -n 's/^ID_SERIAL_SHORT=//p') || vcom_serial=""
    if [ -z "$vcom_serial" ]; then
      # udev names the link usb-<ID_SERIAL>-ifNN, optionally followed by -portN.
      vcom_by_id=${vcom%-if*}
    fi
  else
    echo "VCOM: $tty NOT accessible (plugdev group, udev rule below?)"
    permission_blocked=1
  fi
else
  echo "VCOM: none in /dev/serial/by-id (MCU-Link firmware without VCOM?)"
fi
stream=$(ls /dev/serial/by-id/ 2>/dev/null | grep -i 'kws-firmware_stream' | head -1)
[ -n "$stream" ] && echo "STREAM: $(readlink -f "/dev/serial/by-id/$stream") ($stream)"

# Read each numbered row with its optional board description or exception.
select_probe() {
  awk -F '[[:blank:]][[:blank:]]+' -v serial="$vcom_serial" -v by_id="$vcom_by_id" '
    function matches_port(uid, suffix) {
      if (serial != "") return ("id:" uid) == ("id:" serial)
      if (by_id == "") return 1
      suffix = "_" uid
      return length(by_id) > length(suffix) && substr(by_id, length(by_id) - length(suffix) + 1) == suffix
    }
    function finish_row() {
      if (row == "") return
      if (!matches_port(uid)) {
        if (frdm) other_uid = uid
        return
      }
      if (!frdm) {
        if (serial != "" || by_id != "") vcom_elsewhere = 1
        return
      }
      if (selected == "" || (kind == "check" && target != "n/a")) {
        selected = row
        selected_uid = uid
        kind = (target == "n/a" ? "check" : "ready")
      }
    }
    {
      gsub(/\033\[[0-9;]*m/, "")
      sub(/^[[:blank:]]+/, "")
      sub(/[[:blank:]]+$/, "")
    }
    $1 == "#" && $2 == "Probe/Board" { table = 1; next }
    !table || !NF || /^-+$/ { next }
    $1 ~ /^[0-9]+$/ {
      finish_row()
      name = tolower($2)
      row = (NF == 4 && name ~ /(^| )mcu-link( |$)/ ? $0 : "")
      uid = $3
      target = $4
      frdm = (name ~ /(^| )frdm-mcxn947( |$)/)
      next
    }
    $1 ~ /(Error|Failure)$/ || $1 == "ProbeDisconnected" { row = ""; next }
    tolower($0) ~ /(^|[[:blank:]])frdm-mcxn947$/ { frdm = 1 }
    END {
      finish_row()
      if (selected != "") print kind "\t" selected_uid "\t" selected
      else if (vcom_elsewhere && other_uid != "") print "mismatch\t" other_uid
      else if (by_id != "" && other_uid != "") print "unmatched\t" other_uid
    }
  '
}

pyocd_bin=${KWS_PYOCD:-pyocd}   # as in flash.sh
if probes=$(timeout 30 "$pyocd_bin" list 2>&1); then  # list does not wait for a probe (and has no --no-wait)
  IFS=$'\t' read -r kind uid probe < <(select_probe <<< "$probes")
  case "$kind" in
    ready) echo "PROBE: $probe" ;;
    check)
      # An n/a row can come from USB descriptors alone when the first DAP_Info
      # times out. Open only the probe, without initializing or halting the MCU.
      response=$(timeout 30 "$pyocd_bin" commander --no-init --no-wait --no-config -t cortex_m -u "$uid" -c 'show uid' 2>&1)
      rc=$?
      answered_uid=$(sed -nE 's/^[[:blank:]]*Unique ID:[[:blank:]]+([^[:blank:]]+)[[:blank:]]*$/\1/p' <<< "$response")
      if [ "$rc" -eq 0 ] && [ "$answered_uid" = "$uid" ]; then
        echo "PROBE: $probe"
      else
        echo "PROBE: pyocd could not confirm MCU-Link UID $uid (exit $rc)"
        [ -z "$response" ] || sed 's/^/  /' <<< "$response"
        hint=$connection_hint
        if [ "$rc" -eq 124 ]; then
          hint="The MCU-Link UID check timed out after 30 seconds. $connection_hint"
        fi
      fi ;;
    mismatch)
      echo "PROBE: FRDM-MCXN947 MCU-Link UID $uid"
      hint="Selected VCOM $tty (${vcom_serial:-$vcom}) belongs to another MCU-Link. Disconnect that board so the FRDM-MCXN947 VCOM ($uid) is selected, then retry." ;;
    unmatched)
      echo "PROBE: FRDM-MCXN947 MCU-Link UID $uid"
      hint="Cannot match selected VCOM $tty ($vcom) to the FRDM-MCXN947 probe ($uid). Check the USB serial link and disconnect other MCU-Link boards, then retry." ;;
    *)
      echo "PROBE: pyocd sees no probe ready for the FRDM-MCXN947 MCU-Link${vcom_serial:+ (VCOM serial $vcom_serial)}"
      [ -z "$probes" ] || sed 's/^/  /' <<< "$probes"
      hint=$connection_hint ;;
  esac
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
