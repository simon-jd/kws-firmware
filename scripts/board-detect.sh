#!/usr/bin/env bash
# Is the FRDM-MCXN947 (MCU-Link, USB VID 1fc9) attached and usable without root?
#   bash scripts/board-detect.sh        exit 0 ready, 2 absent, 3 present but blocked (permissions/probe)
# Prints the udev rule for inaccessible nodes and probe diagnostics for connection or command failures.
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
. scripts/lib/vcom.sh

# Read each numbered row with its optional board description or exception.
select_probe() {
  awk -F '[[:blank:]][[:blank:]]+' -v serial="$1" -v by_id="$2" '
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
      if (failed && (frdm || !foreign_model)) {
        if (frdm || serial != "" || by_id != "") fault_uid = uid
        return
      }
      if (!frdm) {
        if (foreign_model) foreign_uid = uid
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
      failed = 0
      foreign_model = (name ~ /frdm-/)
      uid = $3
      target = $4
      frdm = (name ~ /(^| )frdm-mcxn947( |$)/)
      next
    }
    $1 ~ /(Error|Failure)$/ || $1 == "ProbeDisconnected" { failed = 1; next }
    tolower($0) ~ /frdm-/ { foreign_model = 1 }
    tolower($0) ~ /(^|[[:blank:]])frdm-mcxn947$/ { frdm = 1 }
    END {
      finish_row()
      if (selected != "") print kind "\t" selected_uid "\t" selected
      else if (fault_uid != "") print "fault\t" fault_uid
      else if (vcom_elsewhere && other_uid != "") print "mismatch\t" other_uid
      else if (serial == "" && by_id != "" && other_uid != "") print "unmatched\t" other_uid
      else if (foreign_uid != "") print "other\t" foreign_uid
    }
  '
}

pyocd_bin=${KWS_PYOCD:-pyocd}   # as in flash.sh
list_rc=""
list_probes() {
  if [[ -z "$list_rc" ]]; then
    probes=$(timeout 30 "$pyocd_bin" list 2>&1)
    list_rc=$?
  fi
}

# Fetch each node's cached identity without opening the device.
read_usb_properties() {
  local key value
  devpath="" product="" serial=""
  while IFS='=' read -r key value; do
    case $key in
      DEVPATH) devpath=$value ;;
      ID_MODEL) product=$value ;;
      ID_SERIAL_SHORT) serial=$value ;;
    esac
  done < <(udevadm info --query=property --name="$1" 2>/dev/null)
}
usb=$(lsusb -d 1fc9: 2>/dev/null)
if [[ -z "$usb" ]]; then
  echo "BOARD: absent (lsusb -d 1fc9: is empty)"
  exit 2
fi
vcom_path=$(kws_vcom_port)
vcom=${vcom_path##*/}
vcom_by_id=${vcom%-if*}
tty=""
tty_devpath=""
vcom_serial=""
if [[ -n "$vcom_path" ]]; then
  tty=$(readlink -f "$vcom_path")
  read_usb_properties "$tty"
  tty_devpath=$devpath
  vcom_serial=$serial
fi

# The VID is shared with downloaders. Even the MCU-Link PID is shared across
# FRDM kits. Use the product descriptor, then the probe's board info if needed.
nodes=()
rows=()
usb_uids=()
tty_parent=""
unknown_rows=()
unbound_node=""
target_model='(^|[^[:alnum:]])frdm-mcxn947([^[:alnum:]]|$)'
while IFS= read -r line; do
  read -r bus_label bus dev_label dev id_label vid_pid description <<< "$line"
  [[ $bus_label == Bus && $dev_label == Device && $id_label == ID ]] || continue
  [[ $vid_pid == 1fc9:0143 || ${description,,} == *mcu-link* ]] || continue
  node=/dev/bus/usb/$bus/${dev%:}
  read_usb_properties "$node"
  if [[ -n "$devpath" ]]; then
    [[ ! -r "/sys$devpath/product" ]] || IFS= read -r product < "/sys$devpath/product"
    [[ ! -r "/sys$devpath/serial" ]] || IFS= read -r serial < "/sys$devpath/serial"
  fi
  model="${product,,} ${description,,}"
  if [[ ! $model =~ $target_model ]]; then
    [[ $model != *frdm-* ]] || continue
    # A generic USB product name may still have a board-specific VCOM or
    # CMSIS-DAP board description. Bind that evidence to this USB device.
    if [[ -z "$devpath" || "$tty_devpath" != "$devpath/"* || ! ${vcom,,} =~ $target_model ]]; then
      list_probes
      usb_kind=""
      if [[ $list_rc == 0 && -n "$serial" ]]; then
        read -r usb_kind _ < <(select_probe "$serial" "" <<< "$probes")
      fi
      case $usb_kind in
        ready|check) ;;
        other) continue ;;
        *)
          unknown_rows+=("$line")
          [[ -n "$serial" ]] || unbound_node=$node
          continue ;;
      esac
    fi
  fi
  nodes+=("$node")
  rows+=("$line")
  usb_uids+=("$serial")
  if [[ -n "$devpath" && "$tty_devpath" == "$devpath/"* ]]; then tty_parent=$node; fi
done <<< "$usb"

connection_hint="Check the MCU-Link USB connection and the kernel USB log (journalctl -k), then retry."
if (( ${#nodes[@]} == 0 && ${#unknown_rows[@]} == 0 )); then
  echo "BOARD: absent (no FRDM-MCXN947 MCU-Link in lsusb -d 1fc9:)"
  exit 2
fi
list_probes
kind=""
uid=""
probe_serial=$vcom_serial
if [[ -z "$vcom_path" ]] && (( ${#nodes[@]} == 1 )); then probe_serial=${usb_uids[0]}; fi
if (( list_rc == 0 )); then
  IFS=$'\t' read -r kind uid probe < <(select_probe "$probe_serial" "$vcom_by_id" <<< "$probes")
fi
if (( ${#nodes[@]} == 0 )); then
  # When USB exposes no model or serial, only a sole candidate can be
  # associated with the target by enumeration alone.
  rows=("${unknown_rows[@]}")
  if (( ${#unknown_rows[@]} == 1 )) && [[ -n "$unbound_node" && ( $kind == ready || $kind == check ) ]]; then
    nodes=("$unbound_node")
  else
    kind=unidentified
  fi
fi
echo "BOARD: present"
printf '  %s\n' "${rows[@]}"

# Prefer the tty's physical USB parent. With no tty, the selected probe UID
# identifies its node. Never prescribe permission changes for an unrelated peer.
selected_node=$tty_parent
if [[ -z "$selected_node" ]]; then
  for i in "${!nodes[@]}"; do
    serial=${usb_uids[i]:-}
    [[ -n "$serial" ]] || continue
    if [[ -z "$vcom_serial" && -n "$vcom_by_id" ]]; then
      [[ "$vcom_by_id" == *_"$serial" ]] || continue
    else
      [[ "$serial" == "${vcom_serial:-$uid}" ]] || continue
    fi
    selected_node=${nodes[i]}
    break
  done
fi
permission_blocked=0
hint=""
if [[ -n "$selected_node" ]]; then nodes=("$selected_node"); fi
denied=0
accessible=0
for node in "${nodes[@]}"; do
  if ! [ -e "$node" ]; then
    echo "USB: $node missing after lsusb"
  elif ! [ -w "$node" ]; then
    echo "USB: $node NOT writable"
    ((denied++))
  elif ! [ -r "$node" ]; then
    echo "USB: $node NOT readable"
    ((denied++))
  else
    echo "USB: $node writable"
    ((accessible++))
  fi
done
if (( denied && denied == ${#nodes[@]} )); then permission_blocked=1; fi
if (( accessible < ${#nodes[@]} )); then
  hint=$connection_hint
  if (( ${#nodes[@]} > 1 )); then
    hint="Cannot determine which FRDM-MCXN947 USB node is in use. Disconnect the other kit and retry."
  fi
fi

if [[ -n "$vcom_path" ]]; then
  if ! [ -e "$tty" ]; then
    echo "VCOM: ${tty:-$vcom_path} missing"
    hint=$connection_hint
  elif [ -r "$tty" ] && [ -w "$tty" ]; then
    echo "VCOM: $tty ($vcom)"
  else
    echo "VCOM: $tty NOT accessible"
    if (( ${#nodes[@]} )) && [[ -n "$tty_parent" || ${vcom,,} =~ $target_model || $kind == ready || $kind == check ]]; then
      permission_blocked=1
    fi
    hint=$connection_hint
  fi
else
  echo "VCOM: none in /dev/serial/by-id (MCU-Link firmware without VCOM?)"
fi
stream=$(ls /dev/serial/by-id/ 2>/dev/null | grep -i 'kws-firmware_stream' | head -1)
[ -n "$stream" ] && echo "STREAM: $(readlink -f "/dev/serial/by-id/$stream") ($stream)"

if (( list_rc == 0 )); then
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
    unidentified)
      echo "PROBE: could not associate the USB device with a FRDM-MCXN947 probe"
      [[ -z "$probes" ]] || sed 's/^/  /' <<< "$probes"
      hint="Check the MCU-Link board identity. $connection_hint" ;;
    fault)
      echo "PROBE: MCU-Link UID $uid reported an error during FRDM-MCXN947 detection"
      sed 's/^/  /' <<< "$probes"
      hint=$connection_hint ;;
    mismatch)
      echo "PROBE: FRDM-MCXN947 MCU-Link UID $uid"
      sed 's/^/  /' <<< "$probes"
      hint="Selected VCOM $tty (${vcom_serial:-$vcom}) belongs to another MCU-Link. Disconnect that board so the FRDM-MCXN947 VCOM ($uid) is selected, then retry." ;;
    unmatched)
      echo "PROBE: FRDM-MCXN947 MCU-Link UID $uid"
      sed 's/^/  /' <<< "$probes"
      hint="Cannot match selected VCOM $tty ($vcom) to the FRDM-MCXN947 probe ($uid). Check the USB serial link and disconnect other MCU-Link boards, then retry." ;;
    *)
      echo "PROBE: pyocd sees no probe ready for the FRDM-MCXN947 MCU-Link${probe_serial:+ (serial $probe_serial)}"
      [ -z "$probes" ] || sed 's/^/  /' <<< "$probes"
      hint=$connection_hint ;;
  esac
else
  rc=$list_rc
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
