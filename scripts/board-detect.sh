#!/usr/bin/env bash
# Is the FRDM-MCXN947 (MCU-Link, USB VID 1fc9) attached and usable without root?
#   bash scripts/board-detect.sh        exit 0 ready, 2 absent, 3 blocked (enumeration/permissions/probe)
# Prints the udev rule for inaccessible nodes and for an inaccessible stream port, and probe
# diagnostics for connection or command failures.
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh
. scripts/lib/vcom.sh

# Parse the complete pyOCD table once. A board name or an exception on the
# continuation line belongs to the numbered row above it.
probe_inventory() {
  awk -F '[[:blank:]][[:blank:]]+' '
    function finish_row() {
      if (row == "" || uid == "") return
      if (incompatible_part) state = "other"
      else if (frdm) state = failed ? "fault" : (target == "n/a" ? "check" : "ready")
      else if (foreign_model) state = "other"
      else state = failed ? "unknown-fault" : "unknown"
      print state "\t" uid "\t" row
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
      target = tolower($4)
      sub(/^[^[:alnum:]]+[[:blank:]]+/, "", target)  # Drop the optional target-pack availability mark.
      # DAP_Info can supply a part number even when the board name is absent.
      # A compatible chip alone does not identify the kit. A different part excludes it.
      incompatible_part = (target ~ /^[a-z][a-z0-9_-]*[0-9][a-z0-9_-]*$/ &&
                           target !~ /^(cortex|armcm|armv)/ &&
                           target !~ /^mcxn947([^0-9]|$)/)
      frdm = (name ~ /(^| )frdm-mcxn947( |$)/)
      next
    }
    $1 ~ /(Error|Failure)$/ || $1 == "ProbeDisconnected" { failed = 1; next }
    tolower($0) ~ /frdm-/ { foreign_model = 1 }
    tolower($0) ~ /(^|[[:blank:]])frdm-mcxn947$/ { frdm = 1 }
    END { finish_row() }
  '
}

pyocd_bin=${KWS_PYOCD:-pyocd}   # as in flash.sh
declare -A probe_types probe_rows
probe_ids=()
foreign_probes=0
list_probes() {
  probes=$(timeout 30 "$pyocd_bin" list 2>&1)
  list_rc=$?
  if (( list_rc == 0 )); then
    local state id row
    while IFS=$'\t' read -r state id row; do
      [[ -z ${probe_types[$id]+seen} ]] || continue
      probe_ids+=("$id")
      probe_types[$id]=$state
      probe_rows[$id]=$row
      if [[ $state == other ]]; then ((foreign_probes++)); fi
    done < <(probe_inventory <<< "$probes")
  fi
}

# Select the probe for the same VCOM that the other board scripts will use.
# With no selected port or USB serial, prefer a ready board to an n/a row.
select_probe() {
  local id state matched=""
  kind="" uid="" probe="" other_target=""
  for id in "${probe_ids[@]}"; do
    state=${probe_types[$id]}
    if [[ -n "$probe_serial" && "$id" != "$probe_serial" ]] ||
       [[ -z "$probe_serial" && -n "$vcom_by_id" && "$vcom_by_id" != *_"$id" ]]; then
      case $state in ready|check|fault) other_target=$id ;; esac
      continue
    fi
    matched=$state
    case $state in
      ready)
        kind=ready uid=$id probe=${probe_rows[$id]}
        return ;;
      check)
        if [[ $kind != check ]]; then kind=check uid=$id probe=${probe_rows[$id]}; fi ;;
      fault|unknown-fault)
        if [[ -z "$kind" && ( $state == fault || -n "$probe_serial$vcom_by_id" ) ]]; then
          kind=fault uid=$id
        fi ;;
    esac
  done
  if [[ -z "$kind" && -n "$other_target" ]]; then
    uid=$other_target
    if [[ "$matched" == other ]]; then kind=mismatch
    elif [[ -n "$vcom_by_id" && -z "$probe_serial" ]]; then kind=unmatched
    fi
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

# Relate the selected VCOM to one USB node: 0 same device, 1 different device,
# 2 undecided. Parent paths decide first, then serials, then board models.
vcom_relation() {
  local devpath=${usb_paths[$1]} serial=${usb_uids[$1]} model=${usb_models[$1]}
  if [[ -n "$devpath" && -n "$tty_devpath" ]]; then
    [[ "$tty_devpath" == "$devpath/"* ]] && return 0
    return 1
  elif [[ -n "$serial" ]]; then
    if [[ -n "$vcom_serial" ]]; then
      [[ "$vcom_serial" == "$serial" ]] && return 0
    else
      [[ "$vcom_by_id" == *_"$serial" ]] && return 0
    fi
    return 1
  elif [[ $model != unknown && $vcom_model != unknown && $model != "$vcom_model" ]]; then
    return 1
  fi
  return 2
}

absent() {
  echo "BOARD: absent ($1)"
  exit 2
}

only_libusb_trace() {
  awk '
    /^[[:space:]]*$/ || /^-+$/ || /^\[timestamp\] \[threadID\] facility level / { next }
    /^(\[[^]]+\][[:space:]]+)*libusb: (debug|info) / { next }
    { exit 1 }
  '
}

# Read one enumeration. fd 3 carries device rows directly, followed by the
# separately captured stderr and exit status. NUL delimits the three fields.
mapfile -d '' -t listing < <(
  exec 3>&1
  diagnostic=$(lsusb -d 1fc9: 2>&1 >&3)
  printf '\0%s\0%d\0' "$diagnostic" "$?"
)
usb=${listing[0]}
usb_error=${listing[1]}
usb_rc=${listing[2]}
if (( usb_rc == 1 )) && [[ -z "$usb" ]] && only_libusb_trace <<< "$usb_error"; then
  absent "lsusb -d 1fc9: is empty"
fi
if (( usb_rc != 0 )); then
  echo "BOARD: USB enumeration failed (lsusb -d 1fc9:, exit $usb_rc)"
  [[ -z "$usb" ]] || printf '%s\n' "$usb"
  [[ -z "$usb_error" ]] || printf '%s\n' "$usb_error"
  echo "BLOCKED: Check that lsusb is installed and libusb can enumerate USB devices, then retry."
  exit 3
fi
[[ -n "$usb" ]] || absent "lsusb -d 1fc9: is empty"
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
mapfile -t links < <(awk '$1 == "Bus" && $3 == "Device" && $5 == "ID" &&
    ($6 == "1fc9:0143" || tolower($0) ~ /mcu-link/)' <<< "$usb")
link_count=${#links[@]}
link_nodes=()
declare -A usb_rows usb_uids usb_models usb_paths
target_model='(^|[^[:alnum:]])frdm-mcxn947([^[:alnum:]]|$)'
model_of() {
  if [[ $1 =~ $target_model ]]; then echo target
  elif [[ $1 == *frdm-* ]]; then echo foreign
  else echo unknown
  fi
}
vcom_model=$(model_of "${vcom,,}")
for line in "${links[@]}"; do
  read -r _ bus _ dev _ _ description <<< "$line"
  node=/dev/bus/usb/$bus/${dev%:}
  read_usb_properties "$node"
  if [[ -n "$devpath" ]]; then
    [[ ! -r "/sys$devpath/product" ]] || IFS= read -r product < "/sys$devpath/product"
    [[ ! -r "/sys$devpath/serial" ]] || IFS= read -r serial < "/sys$devpath/serial"
  fi
  link_nodes+=("$node")
  usb_rows[$node]=$line
  usb_uids[$node]=$serial
  usb_paths[$node]=$devpath
  usb_models[$node]=$(model_of "${product,,} ${description,,}")
done

# Attach the selected VCOM to the one MCU-Link it can belong to. A node whose
# serial, parent path or board model differs is ruled out, so a recognised
# second kit does not hide the target's VCOM identity.
tty_parent=""
if [[ -e "$tty" ]]; then
  matched_nodes=()
  undecided_nodes=()
  for node in "${link_nodes[@]}"; do
    vcom_relation "$node"
    case $? in
      0) matched_nodes+=("$node") ;;
      2) undecided_nodes+=("$node") ;;
    esac
  done
  if (( ${#matched_nodes[@]} )); then
    tty_parent=${matched_nodes[-1]}
  elif (( ${#undecided_nodes[@]} == 1 )); then
    tty_parent=${undecided_nodes[0]}
  fi
fi
if [[ -n "$tty_parent" ]]; then
  if [[ ${usb_models[$tty_parent]} == unknown ]]; then usb_models[$tty_parent]=$vcom_model; fi
  usb_uids[$tty_parent]=${usb_uids[$tty_parent]:-$vcom_serial}
fi
# A selected port named for, or attached to, another kit is never the target's.
vcom_foreign=0
if [[ $vcom_model == foreign || ( -n "$tty_parent" && ${usb_models[$tty_parent]} == foreign ) ]]; then
  vcom_foreign=1
fi
candidates=()
for node in "${link_nodes[@]}"; do
  [[ ${usb_models[$node]} == foreign ]] || candidates+=("$node")
done

absent_reason="no FRDM-MCXN947 MCU-Link in lsusb -d 1fc9:"
(( ${#candidates[@]} )) || absent "$absent_reason"
list_probes

# A USB serial can classify one generic node directly. Without serials,
# exclude the generic nodes only if the complete MCU-Link inventory is foreign.
all_foreign=0
if (( foreign_probes == link_count && foreign_probes == ${#probe_ids[@]} )); then all_foreign=1; fi
nodes=()
confirmed=0
for node in "${candidates[@]}"; do
  serial=${usb_uids[$node]}
  if [[ ${usb_models[$node]} == target ]]; then
    confirmed=1
  elif [[ -n "$serial" ]]; then
    case ${probe_types[$serial]:-} in
      other)
        if [[ "$node" == "$tty_parent" ]]; then vcom_foreign=1; fi
        continue ;;
      ready|check|fault) confirmed=1 ;;
    esac
  elif (( all_foreign )); then
    continue
  fi
  nodes+=("$node")
done
(( ${#nodes[@]} )) || absent "$absent_reason"

probe_serial=$vcom_serial
if [[ -n "$tty_parent" ]]; then
  probe_serial=${probe_serial:-${usb_uids[$tty_parent]:-}}
elif [[ -z "$vcom_path" ]] && (( ${#nodes[@]} == 1 )); then
  probe_serial=${usb_uids[${nodes[0]}]}
fi
select_probe
if (( vcom_foreign )); then
  # Keep a listed target probe; otherwise name the target by its USB serial.
  case $kind in
    ready|check|fault) ;;
    *)
      uid=$other_target
      if [[ -z "$uid" ]] && (( ${#nodes[@]} == 1 )); then uid=${usb_uids[${nodes[0]}]}; fi ;;
  esac
  kind=mismatch
fi
echo "BOARD: present"
for node in "${nodes[@]}"; do printf '  %s\n' "${usb_rows[$node]}"; done

# Resolve the physical node separately from the probe/port identity. If the
# serials are unavailable, uniform access across possible nodes is sufficient.
possible_nodes=()
selected_node=""
for node in "${nodes[@]}"; do
  serial=${usb_uids[$node]}
  if [[ "$node" == "$tty_parent" ]]; then
    selected_node=$node
    break
  elif [[ -z "$serial" ]]; then
    possible_nodes+=("$node")
  elif [[ -n "$probe_serial" ]]; then
    if [[ "$serial" == "$probe_serial" ]]; then selected_node=$node; fi
  elif [[ -n "$vcom_by_id" ]]; then
    if [[ "$vcom_by_id" == *_"$serial" ]]; then selected_node=$node; fi
  elif [[ "$serial" == "$uid" ]]; then
    selected_node=$node
  fi
done
if [[ -n "$selected_node" ]]; then
  nodes=("$selected_node")
elif [[ $kind == ready || $kind == check ]]; then
  nodes=("${possible_nodes[@]}")
  if (( ${#nodes[@]} == 0 )); then kind=unidentified; fi
fi
if [[ -z "$kind" ]] && (( !confirmed && list_rc == 0 )); then kind=unidentified; fi
connection_hint="Check the MCU-Link USB connection and the kernel USB log (journalctl -k), then retry."
permission_blocked=0
hint=""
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
if (( denied && denied == ${#nodes[@]} )) && [[ $confirmed == 1 || $kind == ready || $kind == check ]]; then
  permission_blocked=1
fi
if (( accessible < ${#nodes[@]} )); then
  hint=$connection_hint
  if (( ${#nodes[@]} > 1 )); then
    hint="Cannot determine which USB node belongs to the selected FRDM-MCXN947. Disconnect the other kit and retry."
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
    if (( ${#nodes[@]} )) && [[ ${vcom,,} =~ $target_model || $kind == ready || $kind == check ||
                                ( -n "$tty_parent" && ${usb_models[$tty_parent]:-} == target ) ]]; then
      permission_blocked=1
    fi
    hint=$connection_hint
  fi
else
  echo "VCOM: none in /dev/serial/by-id (MCU-Link firmware without VCOM?)"
fi
stream=$(ls /dev/serial/by-id/ 2>/dev/null | grep -i 'kws-firmware_stream' | head -1)
stream_blocked=0
if [[ -n "$stream" ]]; then
  stream_node=$(readlink -f "/dev/serial/by-id/$stream")
  if ! [ -e "$stream_node" ]; then
    echo "STREAM: $stream missing"
  elif [ -r "$stream_node" ] && [ -w "$stream_node" ]; then
    echo "STREAM: $stream_node ($stream)"
  else
    echo "STREAM: $stream_node NOT accessible ($stream)"
    stream_blocked=1
  fi
fi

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
      echo "PROBE: FRDM-MCXN947 MCU-Link${uid:+ UID $uid}"
      sed 's/^/  /' <<< "$probes"
      hint="Selected VCOM $tty (${vcom_serial:-$vcom}) belongs to another MCU-Link. Disconnect that board so the FRDM-MCXN947 VCOM${uid:+ ($uid)} is selected, then retry." ;;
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

plugdev_note() {
  if id -nG | tr ' ' '\n' | grep -qx plugdev; then
    echo "  ($USER is already in plugdev: no group change and no new login needed)"
  else
    echo '  sudo usermod -aG plugdev "$USER"   # then log out and back in (a new group applies to new logins)'
  fi
}

# USB1 CDC ACM (VID:PID 2fe3:0004) is not covered by the NXP vendor rule. With an argument, no plugdev note
# (the NXP rule above already printed it).
stream_udev_rule() {
  local rule='SUBSYSTEM=="tty", ATTRS{idVendor}=="2fe3", ATTRS{idProduct}=="0004"'
  rule+=', MODE="0660", GROUP="plugdev", TAG+="uaccess"'
  cat <<EOF
BLOCKED: install this udev rule (needs root), then unplug/replug the board:
  echo '$rule' | sudo tee /etc/udev/rules.d/51-kws-firmware-stream.rules
  sudo udevadm control --reload-rules && sudo udevadm trigger
EOF
  if (( $# == 0 )); then plugdev_note; fi
}

if [[ $permission_blocked == 1 && $kind != mismatch && $kind != unmatched ]]; then
  # The rule installed on the build host (/etc/udev/rules.d/50-nxp-mcu-link.rules): USB, hidraw and VCOM all plugdev.
  cat <<'EOF'
BLOCKED: install this udev rule (needs root), then unplug/replug the board:
  echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="1fc9", MODE="0660", GROUP="plugdev", TAG+="uaccess"
KERNEL=="hidraw*", ATTRS{idVendor}=="1fc9", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="tty", ATTRS{idVendor}=="1fc9", MODE="0660", GROUP="plugdev", TAG+="uaccess"' | sudo tee /etc/udev/rules.d/50-nxp-mcu-link.rules
  sudo udevadm control --reload-rules && sudo udevadm trigger
EOF
  plugdev_note
  if [[ $stream_blocked == 1 ]]; then stream_udev_rule no-note; fi
  exit 3
fi
if [[ $stream_blocked == 1 ]]; then
  stream_udev_rule
  if [[ -z "$hint" ]]; then exit 3; fi
fi
if [ -n "$hint" ]; then
  echo "BLOCKED: $hint"
  exit 3
fi
echo "READY"
