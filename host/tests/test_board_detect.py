"""Offline checks of board detection, probe diagnostics and the plugdev recovery instructions."""

import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DETECT = ROOT / "scripts" / "board-detect.sh"

RULES = [
    'SUBSYSTEM=="usb", ATTR{idVendor}=="1fc9", MODE="0660", GROUP="plugdev", TAG+="uaccess"',
    'KERNEL=="hidraw*", ATTRS{idVendor}=="1fc9", MODE="0660", GROUP="plugdev", TAG+="uaccess"',
    'SUBSYSTEM=="tty", ATTRS{idVendor}=="1fc9", MODE="0660", GROUP="plugdev", TAG+="uaccess"',
]
LSUSB = "Bus 999 Device 999: ID 1fc9:0143 NXP Semiconductors MCU-LINK FRDM-MCXN947 (r0E7) CMSIS-DAP V3.128"
HEADER = "  #   Probe/Board   Unique ID   Target"
TARGET = "NXP Semiconductors MCU-LINK FRDM-MCXN947"
PROBES = f"{HEADER}\n  0   {TARGET}   FAKEUID0   mcxn947"
TARGET_VCOM = "usb-NXP_MCU-LINK_FRDM-MCXN947_FAKEUID0-if02"
OTHER_VCOM = "usb-NXP_MCU-LINK_FRDM-MCXN236_OTHER-UID-if02"
TWO_PROBES = (f"{HEADER}\n  0   NXP MCU-Link FRDM-MCXN236   OTHER-UID   mcxn236\n"
              f"  1   {TARGET}   FAKEUID0   mcxn947")


def _exe(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


STREAM_NAME = "usb-Zephyr_Project_kws-firmware_stream_FAKESERIAL-if00"
STREAM_NODE = "/dev/ttyACM9"
STREAM_RULE = ('SUBSYSTEM=="tty", ATTRS{idVendor}=="2fe3", ATTRS{idProduct}=="0004", '
               'MODE="0660", GROUP="plugdev", TAG+="uaccess"')


def _detect(tmp_path, groups="kwsuser users", *, usb=LSUSB, access="rw", probes=PROBES, probe_rc=0,
            vcom_exists=True, vcom_serial="", vcom_names=(TARGET_VCOM,), property_rc=0,
            query_rc=0, query_output="Unique ID:    FAKEUID0", other_access="rw",
            usb_products=(), vcom_usb=None, usb_rc=0, usb_error="",
            stream_name=None, stream_access="rw", stream_exists=True):
    # Run the real entry point with stand-ins for the host's commands and device nodes.
    scripts = tmp_path / "scripts"
    (scripts / "lib").mkdir(parents=True)
    entry = scripts / DETECT.name
    entry.symlink_to(DETECT)
    (scripts / "lib/vcom.sh").write_text(
        'kws_vcom_port() ( . "$VCOM_HELPER"; kws_vcom_port "$FAKE_BY_ID"; )\n'
    )
    by_id = tmp_path / "by-id"
    by_id.mkdir()
    tty = tmp_path / "ttyACM0"
    for number, name in enumerate(sorted(vcom_names)):
        node = tmp_path / f"ttyACM{number}"
        if vcom_exists:
            node.touch()
        (by_id / name).symlink_to(node)
    # Cached kernel descriptors and the tty's USB parent, independent of node access.
    sysfs = tmp_path / "sys"
    sysfs.mkdir()
    for number, product, serial in usb_products:
        device = sysfs / number
        device.mkdir()
        (device / "product").write_text(product + "\n")
        (device / "serial").write_text(serial + "\n")
    (scripts / "env.sh").write_text("""
lsusb() {
  [[ "$*" == '-d 1fc9:' ]] || return 99
  [[ -z "$FAKE_USB" ]] || echo "$FAKE_USB"
  [[ -z "$FAKE_USB_ERROR" ]] || echo "$FAKE_USB_ERROR" >&2
  return "$FAKE_USB_RC"
}
udevadm() {
  [[ "$1 $2" == 'info --query=property' ]] || return 1
  case "$3" in
    --name=/dev/bus/usb/999/*)
      local dev=${3##*/}
      [[ -d "$FAKE_SYS/$dev" ]] || return 1
      echo "DEVPATH=/devices/offline/usb/$dev"
      echo "ID_MODEL=$(cat "$FAKE_SYS/$dev/product")"
      echo "ID_SERIAL_SHORT=$(cat "$FAKE_SYS/$dev/serial")"
      return ;;
    "--name=$FAKE_VCOM")
      if [[ -n "$FAKE_PARENT" ]]; then echo "DEVPATH=/devices/offline/usb/$FAKE_PARENT/tty/ttyACM0"; fi ;;
    *) return 1 ;;
  esac
  (( FAKE_PROPERTY_RC == 0 )) || return "$FAKE_PROPERTY_RC"
  echo "ID_SERIAL=$FAKE_ID_SERIAL"
  if [[ -n "$FAKE_SERIAL" ]]; then echo "ID_SERIAL_SHORT=$FAKE_SERIAL"; fi
}
id() { [[ "$*" == '-nG' ]] && echo "$FAKE_GROUPS"; }
ls() {
  [[ "$1" == /dev/serial/by-id/ ]] || return 1
  if [[ -n "$FAKE_STREAM" ]]; then echo "$FAKE_STREAM"; fi
}
readlink() {
  if [[ "$1" == -f && -n "$FAKE_STREAM" && "$2" == "/dev/serial/by-id/$FAKE_STREAM" ]]; then
    echo /dev/ttyACM9
    return 0
  fi
  command readlink "$@"
}
# Model access(2) even when the tests run as root. All other predicates use bash's builtin.
function [ {
  if [[ "${2-}" == /dev/bus/usb/999/999 || "${2-}" == /dev/bus/usb/999/998 ]]; then
    local mode=$FAKE_ACCESS
    if [[ "$2" == */998 ]]; then mode=$FAKE_OTHER_ACCESS; fi
    case "$1" in
      -e) [[ -n "$mode" ]]; return ;;
      -r) [[ "$mode" == *r* ]]; return ;;
      -w) [[ "$mode" == *w* ]]; return ;;
    esac
  elif [[ "${2-}" == /dev/ttyACM9 ]]; then
    case "$1" in
      -e) [[ "$FAKE_STREAM_EXISTS" == 1 ]]; return ;;
      -r) [[ "$FAKE_STREAM_EXISTS" == 1 && "$FAKE_STREAM_ACCESS" == *r* ]]; return ;;
      -w) [[ "$FAKE_STREAM_EXISTS" == 1 && "$FAKE_STREAM_ACCESS" == *w* ]]; return ;;
    esac
  fi
  builtin [ "$@"
}
""")
    pyocd = tmp_path / "pyocd"
    _exe(pyocd, """
case "$1" in
  list)
    [[ "$#" == 1 ]] || exit 99
    echo called > "$FAKE_CALL"
    if (( FAKE_RC )); then exec >&2; fi
    echo "$FAKE_PROBES"
    exit "$FAKE_RC" ;;
  commander)
    printf '%s\\n' "$@" > "$FAKE_QUERY_ARGS"
    if (( FAKE_QUERY_RC )); then exec >&2; fi
    echo "$FAKE_QUERY_OUTPUT"
    exit "$FAKE_QUERY_RC" ;;
  *) exit 99 ;;
esac
""")
    env = dict(os.environ, USER="kwsuser", KWS_PYOCD=str(pyocd), FAKE_VCOM=str(tty), FAKE_USB=usb,
               VCOM_HELPER=str(ROOT / "scripts/lib/vcom.sh"), FAKE_BY_ID=str(by_id),
               FAKE_ID_SERIAL=min(vcom_names, default="").removeprefix("usb-").rsplit("-if", 1)[0],
               FAKE_PROPERTY_RC=str(property_rc), FAKE_SYS=str(sysfs), FAKE_PARENT=vcom_usb or "",
               FAKE_OTHER_ACCESS=other_access, FAKE_USB_RC=str(usb_rc), FAKE_USB_ERROR=usb_error,
               FAKE_GROUPS=groups, FAKE_ACCESS=access, FAKE_PROBES=probes, FAKE_RC=str(probe_rc),
               FAKE_SERIAL=vcom_serial, FAKE_CALL=str(tmp_path / "pyocd-called"),
               FAKE_QUERY_ARGS=str(tmp_path / "query-args"), FAKE_QUERY_OUTPUT=query_output,
               FAKE_QUERY_RC=str(query_rc), FAKE_STREAM=stream_name or "",
               FAKE_STREAM_ACCESS=stream_access,
               FAKE_STREAM_EXISTS="1" if stream_exists else "0")
    return subprocess.run(["bash", str(entry)], capture_output=True, text=True, env=env, timeout=120)


def _hint(out: str) -> list[str]:
    assert "BLOCKED:" in out, out
    return out[out.index("BLOCKED:"):].splitlines()


def test_blocked_hint_prints_the_installed_rule_with_plugdev(tmp_path):
    r = _detect(tmp_path, "kwsuser adm plugdev users", access="r")
    assert r.returncode == 3, r.stdout + r.stderr
    assert "USB: /dev/bus/usb/999/999 NOT writable" in r.stdout, r.stdout
    probe = [line for line in r.stdout.splitlines() if line.startswith("PROBE:")]
    assert probe and "FAKEUID0" in probe[0], r.stdout  # the stand-in answered, not a real probe
    hint = _hint(r.stdout)
    rules = [line.strip().removeprefix("echo '").removesuffix(
        "' | sudo tee /etc/udev/rules.d/50-nxp-mcu-link.rules") for line in hint if "1fc9" in line]
    assert rules == RULES, hint
    assert any("sudo tee /etc/udev/rules.d/50-nxp-mcu-link.rules" in line for line in hint), hint
    assert any("udevadm control --reload-rules" in line and "udevadm trigger" in line for line in hint), hint
    assert "dialout" not in r.stdout, r.stdout


def test_blocked_hint_adds_plugdev_only_when_missing(tmp_path):
    r = _detect(tmp_path, "kwsuser users", access="r")
    assert r.returncode == 3, r.stdout + r.stderr
    usermod = [line.strip() for line in _hint(r.stdout) if "usermod" in line]
    assert len(usermod) == 1, r.stdout
    cmd, _, note = usermod[0].partition("#")
    assert cmd.split() == ["sudo", "usermod", "-aG", "plugdev", '"$USER"'], usermod
    assert "log out" in note, usermod
    assert "dialout" not in r.stdout, r.stdout


def test_blocked_hint_skips_usermod_when_already_in_plugdev(tmp_path):
    r = _detect(tmp_path, "kwsuser adm plugdev users", access="r")
    assert r.returncode == 3, r.stdout + r.stderr
    hint = _hint(r.stdout)
    assert not [line for line in hint if "usermod" in line], hint
    assert any("already in plugdev" in line for line in hint), hint


def test_board_detect_has_no_dialout_hint():
    """The VCOM tty is plugdev too (the rule above): no message points at dialout."""
    assert "dialout" not in DETECT.read_text()


def test_absent_board_exits_before_listing_probes(tmp_path):
    r = _detect(tmp_path, usb="")
    assert r.returncode == 2
    assert r.stdout.startswith("BOARD: absent")
    assert not (tmp_path / "pyocd-called").exists()


def test_accessible_usb_and_listed_probe_are_ready(tmp_path):
    r = _detect(tmp_path)
    assert r.returncode == 0, r.stdout
    assert r.stdout.startswith("BOARD: present")
    assert "USB: /dev/bus/usb/999/999 writable" in r.stdout
    assert f"VCOM: {tmp_path}/ttyACM0" in r.stdout
    assert "FAKEUID0" in r.stdout
    assert r.stdout.splitlines()[-1] == "READY"


@pytest.mark.parametrize("output", [
    "No available debug probes are connected",
    "0000123 E CMSIS-DAP transport failed [usb]\nNo available debug probes are connected",
    "Warning: MCU-Link stopped responding\nNo available debug probes are connected",
])
def test_accessible_usb_without_a_listed_probe(tmp_path, output):
    r = _detect(tmp_path, probes=output)
    assert r.returncode == 3, r.stdout
    assert "PROBE: pyocd sees no probe" in r.stdout
    assert all(line in r.stdout for line in output.splitlines()), r.stdout
    assert any("USB" in line and "kernel" in line for line in _hint(r.stdout))
    assert "udev" not in r.stdout


def test_list_failure_preserves_exit_status_and_diagnostics(tmp_path):
    output = "USB backend initialization failed\nSee backend diagnostic above"
    r = _detect(tmp_path, probes=output, probe_rc=7)
    assert r.returncode == 3, r.stdout
    assert "pyocd list failed" in r.stdout and "exit 7" in r.stdout
    assert all(line in r.stdout for line in output.splitlines()), r.stdout
    assert any("pyocd" in line for line in _hint(r.stdout))
    assert "udev" not in r.stdout


def test_missing_usb_node_after_enumeration(tmp_path):
    r = _detect(tmp_path, access="")
    assert r.returncode == 3, r.stdout
    assert "USB: /dev/bus/usb/999/999 missing" in r.stdout
    assert any("USB" in line for line in _hint(r.stdout))
    assert "udev" not in r.stdout


def test_write_only_usb_node_reports_permission_block(tmp_path):
    r = _detect(tmp_path, access="w")
    assert r.returncode == 3, r.stdout
    assert "USB: /dev/bus/usb/999/999 NOT readable" in r.stdout
    assert "install this udev rule" in _hint(r.stdout)[0]


def test_vcom_node_disappears_after_lookup(tmp_path):
    r = _detect(tmp_path, vcom_exists=False)
    assert r.returncode == 3, r.stdout
    assert f"VCOM: {tmp_path}/ttyACM0 missing" in r.stdout
    assert any("USB" in line for line in _hint(r.stdout))
    assert "udev" not in r.stdout


def test_list_timeout_without_diagnostics(tmp_path):
    r = _detect(tmp_path, probes="", probe_rc=124)
    assert r.returncode == 3, r.stdout
    assert "exit 124" in r.stdout
    assert any("timed out" in line and "USB" in line for line in _hint(r.stdout))
    assert "udev" not in r.stdout


@pytest.mark.parametrize(("records", "serial"), [
    ([f"0   {TARGET}   FAKEUID0   n/a", "    ProbeError   CMSIS-DAP transport timed out"], ""),
    (["0   ARM DAPLink CMSIS-DAP   OTHER-UID   n/a"], ""),
    (["0   NXP MCU-LINK FRDM-MCXN236   OTHER-UID   n/a"], ""),
    ([f"0   {TARGET}   OTHER-UID   mcxn947"], "FAKEUID0"),
    ([f"0   {TARGET}   FAKEUID0   n/a", "    ProbeDisconnected   probe unplugged", "",
      f"1   {TARGET}   OTHER-UID   mcxn947"], "FAKEUID0"),
])
def test_unusable_or_unrelated_probe_keeps_diagnostics(tmp_path, records, serial):
    r = _detect(tmp_path, probes="\n".join([HEADER, *records]), vcom_serial=serial)
    assert r.returncode == 3, r.stdout
    assert all(line in r.stdout for line in records if line), r.stdout
    assert "FRDM-MCXN947" in next(line for line in r.stdout.splitlines() if line.startswith("PROBE:"))
    assert any("USB" in line and "kernel" in line for line in _hint(r.stdout))
    assert "READY" not in r.stdout and "udev" not in r.stdout


def test_colorized_list_is_ready(tmp_path):
    row = f"  \x1b[35m0   \x1b[32m{TARGET}   \x1b[36mFAKEUID0   \x1b[2m\x1b[37mn/a\x1b[0m"
    r = _detect(tmp_path, probes=f"{HEADER}\n{row}\n\x1b[0m")
    assert r.returncode == 0, r.stdout
    assert "FAKEUID0" in r.stdout and r.stdout.splitlines()[-1] == "READY"


@pytest.mark.parametrize("row", [
    f"1   {TARGET}   FAKEUID0   ✖︎ mcxn947vdft\n    NXP   FRDM-MCXN947",
    "1   NXP MCU-Link   FAKEUID0   ✔︎ mcxn947vdft\n    NXP   FRDM-MCXN947",
])
def test_ready_probe_after_an_unrelated_inaccessible_probe(tmp_path, row):
    records = [HEADER, "0   ARM DAPLink CMSIS-DAP   OTHER-UID   n/a",
               "    ProbeError   transport timed out", "", row]
    r = _detect(tmp_path, probes="\n".join(records), vcom_serial="FAKEUID0")
    assert r.returncode == 0, r.stdout
    chosen = next(line for line in r.stdout.splitlines() if line.startswith("PROBE:"))
    assert "FAKEUID0" in chosen and "OTHER-UID" not in chosen
    assert r.stdout.splitlines()[-1] == "READY"


AMBIGUOUS = f"{HEADER}\n  0   {TARGET}   FAKEUID0   n/a"


def test_legacy_probe_without_board_info_answers_without_target_init(tmp_path):
    r = _detect(tmp_path, probes=AMBIGUOUS, vcom_serial="FAKEUID0")
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "READY", r.stdout
    assert (tmp_path / "query-args").read_text().splitlines() == [
        "commander", "--no-init", "--no-wait", "--no-config", "-t", "cortex_m",
        "-u", "FAKEUID0", "-c", "show uid",
    ]


@pytest.mark.parametrize(("rc", "reply"), [
    (4, "Error while initing target: Timeout reading from probe FAKEUID0"),
    (124, ""),
    (0, "Unique ID:    FAKEUID01"),  # pyOCD's UID selector accepts substrings.
])
def test_unconfirmed_probe_with_same_list_entry_is_blocked(tmp_path, rc, reply):
    r = _detect(tmp_path, probes=AMBIGUOUS, vcom_serial="FAKEUID0", query_rc=rc, query_output=reply)
    assert r.returncode == 3, r.stdout
    assert "FAKEUID0" in r.stdout and "READY" not in r.stdout and "udev" not in r.stdout
    if rc:
        assert f"exit {rc}" in r.stdout
    if reply:
        assert reply in r.stdout
    assert any("USB" in line and "kernel" in line for line in _hint(r.stdout))


@pytest.mark.parametrize("description", ["NXP   Generic MCXN947VDFT", "Generic MCXN947VDFT"])
def test_optional_board_name_can_be_absent(tmp_path, description):
    probes = f"{HEADER}\n  0   {TARGET}   FAKEUID0   ✖︎ mcxn947vdft\n      {description}"
    r = _detect(tmp_path, probes=probes, vcom_serial="FAKEUID0")
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "READY", r.stdout
    assert not (tmp_path / "query-args").exists()


def test_selected_vcom_matches_another_listed_board(tmp_path):
    probes = (f"{HEADER}\n  0   NXP MCU-Link FRDM-MCXN236   OTHER-UID   ✖︎ mcxn236\n"
              f"      NXP   FRDM-MCXN236\n  1   {TARGET}   FAKEUID0   ✖︎ mcxn947vdft")
    r = _detect(tmp_path, probes=probes, vcom_serial="OTHER-UID")
    assert r.returncode == 3 and "READY" not in r.stdout, r.stdout
    hint = _hint(r.stdout)[0]
    assert all(word in hint for word in ("VCOM", "OTHER-UID", "FRDM-MCXN947", "FAKEUID0")), hint
    assert "udev" not in r.stdout and not (tmp_path / "query-args").exists()


@pytest.mark.parametrize("property_rc", [0, 1], ids=["no-short-serial", "query-failed"])
@pytest.mark.parametrize(("names", "expected"), [
    ((OTHER_VCOM, TARGET_VCOM), 3),
    ((TARGET_VCOM,), 0),
], ids=["other-port-first", "target-port"])
def test_selected_by_id_port_without_a_short_serial(tmp_path, property_rc, names, expected):
    usb = LSUSB + "\nBus 999 Device 998: ID 1fc9:0143 NXP MCU-LINK FRDM-MCXN236"
    r = _detect(tmp_path, usb=usb, probes=TWO_PROBES, vcom_names=names, property_rc=property_rc)
    assert min(names) in r.stdout
    assert r.returncode == expected, r.stdout
    if expected == 0:
        assert r.stdout.splitlines()[-1] == "READY"
    else:
        assert all(word in _hint(r.stdout)[0] for word in ("VCOM", "FRDM-MCXN947", "FAKEUID0"))
        assert "READY" not in r.stdout and "udev" not in r.stdout


@pytest.mark.parametrize("name", [
    "usb-NXP_MCU-LINK-if02",
    "usb-NXP_MCU-LINK_FRDM-MCXN947_XFAKEUID0-if02",
    "usb-NXP_MCU-LINK_FRDM-MCXN947_FAKEUID01-if02",
])
def test_unmatched_by_id_port_cannot_use_another_probes_uid(tmp_path, name):
    r = _detect(tmp_path, probes=PROBES, vcom_names=(name,), property_rc=1)
    assert r.returncode == 3 and "READY" not in r.stdout, r.stdout
    assert name in r.stdout and "VCOM" in _hint(r.stdout)[0]
    assert "FAKEUID0" in _hint(r.stdout)[0] and "udev" not in r.stdout


def test_by_id_selects_matching_uid_from_two_boards_of_the_same_model(tmp_path):
    probes = f"{HEADER}\n  0   {TARGET}   OTHER-UID   mcxn947\n  1   {TARGET}   FAKEUID0   mcxn947"
    r = _detect(tmp_path, probes=probes, property_rc=1)
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "READY", r.stdout
    chosen = next(line for line in r.stdout.splitlines() if line.startswith("PROBE:"))
    assert "FAKEUID0" in chosen and "OTHER-UID" not in chosen


OTHER_USB = "Bus 999 Device 998: ID 1fc9:0143 NXP MCU-LINK FRDM-MCXN236"
DOWNLOADER = "Bus 999 Device 998: ID 1fc9:012b NXP i.MX Serial Downloader"
GENERIC_LINK = "Bus 999 Device 999: ID 1fc9:0143 NXP Semiconductors MCU-Link"


@pytest.mark.parametrize("property_rc", [0, 1])
@pytest.mark.parametrize("fault_first", [True, False])
def test_selected_probe_error_survives_a_healthy_peer(tmp_path, property_rc, fault_first):
    fault = f"{TARGET}   FAKEUID0   n/a\n      ProbeError   CMSIS-DAP transport timed out"
    peer = f"{TARGET}   OTHER-UID   mcxn947"
    rows = [fault, peer] if fault_first else [peer, fault]
    probes = HEADER + "".join(f"\n  {i}   {row}" for i, row in enumerate(rows))
    r = _detect(tmp_path, probes=probes, property_rc=property_rc)
    assert r.returncode == 3, r.stdout
    assert "CMSIS-DAP transport timed out" in r.stdout
    assert "FAKEUID0" in next(line for line in r.stdout.splitlines() if line.startswith("PROBE:"))
    assert "kernel" in _hint(r.stdout)[0] and "udev" not in r.stdout


@pytest.mark.parametrize("usb", [DOWNLOADER, OTHER_USB, DOWNLOADER + "\n" + OTHER_USB])
def test_only_unrelated_usb_devices_are_absent(tmp_path, usb):
    r = _detect(tmp_path, usb=usb, vcom_names=(), probes="", other_access="r")
    assert r.returncode == 2 and r.stdout.startswith("BOARD: absent"), r.stdout
    assert not (tmp_path / "pyocd-called").exists()
    assert "udev" not in r.stdout


@pytest.mark.parametrize("other", [OTHER_USB, DOWNLOADER])
@pytest.mark.parametrize("access", ["r", "w", ""])
def test_other_usb_nodes_do_not_block_a_healthy_board(tmp_path, other, access):
    r = _detect(tmp_path, usb=other + "\n" + LSUSB, other_access=access)
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "READY", r.stdout
    assert "/dev/bus/usb/999/998" not in r.stdout
    assert "udev" not in r.stdout


@pytest.mark.parametrize("selected_access,peer_access,expected", [("rw", "r", 0), ("r", "rw", 3)])
def test_same_model_checks_the_selected_usb_parent(tmp_path, selected_access, peer_access, expected):
    peer = LSUSB.replace("Device 999", "Device 998")
    devices = [("999", TARGET, ""), ("998", TARGET, "")]
    r = _detect(tmp_path, usb=peer + "\n" + LSUSB, usb_products=devices, vcom_usb="999",
                access=selected_access, other_access=peer_access)
    assert r.returncode == expected, r.stdout
    assert ("install this udev rule" in r.stdout) == (expected == 3)


@pytest.mark.parametrize("model,expected", [("FRDM-MCXN947", 3), ("FRDM-MCXN236", 2)])
def test_generic_lsusb_name_uses_cached_product_even_when_node_is_denied(tmp_path, model, expected):
    r = _detect(tmp_path, usb=GENERIC_LINK, usb_products=[("999", f"MCU-LINK {model}", "FAKEUID0")],
                access="r", vcom_names=(), probes="")
    assert r.returncode == expected, r.stdout
    assert ("install this udev rule" in r.stdout) == (expected == 3)


def test_generic_usb_product_with_board_name_only_in_probe_table(tmp_path):
    row = "0   NXP MCU-Link   FAKEUID0   mcxn947vdft\n      NXP   FRDM-MCXN947"
    r = _detect(tmp_path, usb=GENERIC_LINK, usb_products=[("999", "MCU-Link", "FAKEUID0")],
                vcom_names=(), probes=f"{HEADER}\n{row}")
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "READY", r.stdout


@pytest.mark.parametrize("usb_uid,probe_model,expected", [
    ("", "FRDM-MCXN947", 0),
    ("OTHER-UID", "FRDM-MCXN947", 3),
    ("FAKEUID0", "FRDM-MCXN236", 2),
])
def test_sole_generic_usb_probe_identity(tmp_path, usb_uid, probe_model, expected):
    row = f"0   NXP MCU-Link   FAKEUID0   n/a\n      NXP   {probe_model}"
    r = _detect(tmp_path, usb=GENERIC_LINK, usb_products=[("999", "MCU-Link", usb_uid)],
                vcom_names=(), probes=f"{HEADER}\n{row}")
    assert r.returncode == expected, r.stdout
    assert ("READY" in r.stdout) == (expected == 0)
    assert "udev" not in r.stdout


def test_no_vcom_does_not_use_a_peer_instead_of_the_known_usb_serial(tmp_path):
    row = f"0   {TARGET}   OTHER-UID   mcxn947"
    r = _detect(tmp_path, usb_products=[("999", TARGET, "FAKEUID0")], vcom_names=(),
                probes=f"{HEADER}\n{row}")
    assert r.returncode == 3 and "READY" not in r.stdout, r.stdout
    assert row in r.stdout


GENERIC_PEER = GENERIC_LINK.replace("Device 999", "Device 998")
GENERIC_TARGET_PORT = "usb-NXP_MCU-LINK_CMSIS-DAP_FAKEUID0-if02"
GENERIC_OTHER_PORT = "usb-NXP_MCU-LINK_CMSIS-DAP_OTHER-UID-if02"
GENERIC_PROBES = (f"{HEADER}\n  0   NXP MCU-Link   FAKEUID0   mcxn947vdft\n      NXP   FRDM-MCXN947"
                  "\n  1   NXP MCU-Link   OTHER-UID   mcxn236\n      NXP   FRDM-MCXN236")
FOREIGN_PROBE = f"{HEADER}\n  0   NXP MCU-Link   OTHER-UID   mcxn236\n      NXP   FRDM-MCXN236"


@pytest.mark.parametrize("usb", [GENERIC_LINK + "\n" + GENERIC_PEER, GENERIC_PEER + "\n" + GENERIC_LINK])
@pytest.mark.parametrize("port", [GENERIC_TARGET_PORT, GENERIC_OTHER_PORT])
def test_generic_usb_pair_keeps_the_selected_ports_board_identity(tmp_path, usb, port):
    r = _detect(tmp_path, usb=usb, probes=GENERIC_PROBES, vcom_names=(port,), property_rc=1)
    assert "udev" not in r.stdout
    if port == GENERIC_TARGET_PORT:
        assert r.returncode == 0 and r.stdout.splitlines()[-1] == "READY", r.stdout
        assert "FAKEUID0" in next(line for line in r.stdout.splitlines() if line.startswith("PROBE:"))
    else:
        assert r.returncode == 3, r.stdout
        assert all(word in _hint(r.stdout)[0] for word in ("VCOM", "FAKEUID0", "OTHER-UID", "Disconnect"))


@pytest.mark.parametrize("ports", [(GENERIC_OTHER_PORT,), ()])
def test_generic_usb_only_foreign_board_is_absent(tmp_path, ports):
    r = _detect(tmp_path, usb=GENERIC_PEER, probes=FOREIGN_PROBE, vcom_names=ports, property_rc=1)
    assert r.returncode == 2 and r.stdout.startswith("BOARD: absent"), r.stdout


def test_foreign_board_does_not_identify_a_second_unlisted_generic_link(tmp_path):
    r = _detect(tmp_path, usb=GENERIC_LINK + "\n" + GENERIC_PEER, probes=FOREIGN_PROBE,
                vcom_names=(GENERIC_OTHER_PORT,), property_rc=1)
    assert r.returncode == 3 and "READY" not in r.stdout, r.stdout
    assert "OTHER-UID" in r.stdout and "udev" not in r.stdout


def test_generic_pair_with_mixed_permissions_and_no_parent_is_ambiguous(tmp_path):
    r = _detect(tmp_path, usb=GENERIC_LINK + "\n" + GENERIC_PEER, probes=GENERIC_PROBES,
                vcom_names=(GENERIC_TARGET_PORT,), property_rc=1, other_access="r")
    assert r.returncode == 3 and "Disconnect" in _hint(r.stdout)[0], r.stdout
    assert "udev" not in r.stdout


@pytest.mark.parametrize(("status", "error", "usb"), [
    (127, "lsusb: command not found", ""),
    (1, "unable to initialize libusb: -99", ""),
    (2, "", ""),
    (1, "USB enumeration interrupted", LSUSB),
])
def test_usb_enumeration_failure_is_blocked(tmp_path, status, error, usb):
    r = _detect(tmp_path, usb=usb, usb_rc=status, usb_error=error)
    assert r.returncode == 3 and r.stdout.startswith("BOARD:"), r.stdout
    assert "absent" not in r.stdout and "udev" not in r.stdout
    assert f"exit {status}" in r.stdout and error in r.stdout
    assert "lsusb" in _hint(r.stdout)[0] and not (tmp_path / "pyocd-called").exists()


def test_lsusb_no_matching_vendor_is_absent(tmp_path):
    r = _detect(tmp_path, usb="", usb_rc=1)
    assert r.returncode == 2 and r.stdout.startswith("BOARD: absent"), r.stdout
    assert not (tmp_path / "pyocd-called").exists()


@pytest.mark.parametrize(("target_access", "peer_access", "permission_hint"), [("r", "rw", True), ("rw", "r", False)])
def test_list_failure_still_checks_usb_access_for_the_serial_in_by_id(tmp_path, target_access, peer_access,
                                                                     permission_hint):
    peer = LSUSB.replace("Device 999", "Device 998")
    r = _detect(tmp_path, usb=peer + "\n" + LSUSB, vcom_names=(GENERIC_TARGET_PORT,), property_rc=1,
                usb_products=[("999", TARGET, "FAKEUID0"), ("998", TARGET, "OTHER-UID")],
                access=target_access, other_access=peer_access, probes="backend unavailable", probe_rc=7)
    assert r.returncode == 3 and "backend unavailable" in r.stdout, r.stdout
    assert ("install this udev rule" in _hint(r.stdout)[0]) == permission_hint
    assert not any(line.startswith("USB:") and "/998 " in line for line in r.stdout.splitlines())


@pytest.mark.parametrize("parent", [None, "999"], ids=["udev-unavailable", "usb-parent"])
def test_single_named_vcom_identifies_inaccessible_generic_usb(tmp_path, parent):
    devices = [("999", "MCU-Link", "")] if parent else []
    error = "[Errno 13] Permission denied while trying to interrogate a USB device (VID=1fc9 PID=0143)"
    r = _detect(tmp_path, usb=GENERIC_LINK, usb_products=devices, vcom_usb=parent,
                property_rc=0 if parent else 1, access="r", probes=error)
    assert r.returncode == 3 and r.stdout.startswith("BOARD: present"), r.stdout
    assert "NOT writable" in r.stdout and error in r.stdout
    assert all(rule in r.stdout for rule in RULES)
    assert "install this udev rule" in _hint(r.stdout)[0]


def test_named_vcom_does_not_identify_a_usb_node_with_a_different_serial(tmp_path):
    r = _detect(tmp_path, usb=GENERIC_LINK, usb_products=[("999", "MCU-Link", "OTHER-UID")],
                access="r", probes="No available debug probes are connected")
    assert r.returncode == 3 and "NOT writable" in r.stdout, r.stdout
    assert "install this udev rule" not in r.stdout


@pytest.mark.parametrize("known_serial", [True, False], ids=["usb-serial", "no-properties"])
@pytest.mark.parametrize("target", ["mcxn236", "✖︎ mcxn236vdft", "✔︎ lpc55s69"])
def test_foreign_part_without_optional_board_name_is_absent(tmp_path, known_serial, target):
    part = target.split()[-1].upper()
    row = f"0   NXP MCU-Link CMSIS-DAP   OTHER-UID   {target}\n      NXP   Generic {part}"
    devices = [("999", "MCU-Link", "OTHER-UID")] if known_serial else []
    r = _detect(tmp_path, usb=GENERIC_LINK, usb_products=devices, probes=f"{HEADER}\n{row}",
                vcom_names=(GENERIC_OTHER_PORT,), property_rc=0 if known_serial else 1)
    assert r.returncode == 2 and r.stdout.startswith("BOARD: absent"), r.stdout


@pytest.mark.parametrize("target", ["n/a", "unknown", "cortex_m", "✖︎ ARMCM33", "✖︎ mcxn947vdft"])
def test_unidentified_kit_is_not_excluded_on_generic_or_compatible_target(tmp_path, target):
    row = f"0   NXP MCU-Link   OTHER-UID   {target}"
    r = _detect(tmp_path, usb=GENERIC_LINK, probes=f"{HEADER}\n{row}", vcom_names=(GENERIC_OTHER_PORT,))
    assert r.returncode == 3 and r.stdout.startswith("BOARD: present"), r.stdout
    assert "READY" not in r.stdout


def test_unlisted_generic_node_is_not_excluded_by_one_foreign_part(tmp_path):
    probes = f"{HEADER}\n0   NXP MCU-Link   OTHER-UID   ✖︎ mcxn236\n      NXP   Generic MCXN236"
    r = _detect(tmp_path, usb=GENERIC_LINK + "\n" + GENERIC_PEER, probes=probes,
                vcom_names=(GENERIC_OTHER_PORT,), property_rc=1)
    assert r.returncode == 3 and r.stdout.startswith("BOARD: present"), r.stdout
    assert "OTHER-UID" in r.stdout and "READY" not in r.stdout


LIBUSB_DEBUG_LOG = (
    "[timestamp] [threadID] facility level [function call] <message>\n"
    "--------------------------------------------------------------------------------\n"
    "[ 0.000014] [00242300] libusb: debug [libusb_get_device_list]  "
)


@pytest.mark.parametrize("error", ["", "unable to initialize libusb: -99",
                                  "[ 0.000015] [00242300] libusb: error [op_init] cannot open usbfs"])
def test_lsusb_empty_listing_with_debug_output(tmp_path, error):
    diagnostic = LIBUSB_DEBUG_LOG + ("\n" + error if error else "")
    r = _detect(tmp_path, usb="", usb_rc=1, usb_error=diagnostic)
    assert not (tmp_path / "pyocd-called").exists()
    if error:
        assert r.returncode == 3 and error in r.stdout, r.stdout
        assert "exit 1" in r.stdout and "lsusb" in _hint(r.stdout)[0]
    else:
        assert r.returncode == 2 and r.stdout.startswith("BOARD: absent"), r.stdout


def test_debug_output_on_stderr_cannot_supply_a_usb_device(tmp_path):
    r = _detect(tmp_path, usb="", usb_error=LIBUSB_DEBUG_LOG + "\n" + LSUSB)
    assert r.returncode == 2 and r.stdout.startswith("BOARD: absent"), r.stdout
    assert not (tmp_path / "pyocd-called").exists()


@pytest.mark.parametrize("foreign_source", ["lsusb", "usb-product", "probe-uid"])
@pytest.mark.parametrize("target_first", [True, False])
def test_denied_target_with_identifiable_foreign_peer(tmp_path, foreign_source, target_first):
    devices = []
    peer = OTHER_USB if foreign_source == "lsusb" else GENERIC_PEER
    if foreign_source != "lsusb":
        product = "MCU-LINK FRDM-MCXN236" if foreign_source == "usb-product" else "MCU-Link"
        devices = [("998", product, "OTHER-UID")]
    rows = (GENERIC_LINK, peer) if target_first else (peer, GENERIC_LINK)
    error = "[Errno 13] Permission denied"
    r = _detect(tmp_path, usb="\n".join(rows), access="r", usb_products=devices, property_rc=1,
                probes=f"{error}\n{FOREIGN_PROBE}")
    assert r.returncode == 3 and error in r.stdout, r.stdout
    assert "USB: /dev/bus/usb/999/999 NOT writable" in r.stdout
    assert "install this udev rule" in _hint(r.stdout)[0] and all(rule in r.stdout for rule in RULES)


def test_named_target_port_does_not_identify_one_of_two_unknown_usb_nodes(tmp_path):
    r = _detect(tmp_path, usb=f"{GENERIC_LINK}\n{GENERIC_PEER}", access="r", property_rc=1,
                probes="No available debug probes are connected")
    assert r.returncode == 3 and "READY" not in r.stdout, r.stdout
    assert "install this udev rule" not in r.stdout


@pytest.mark.parametrize("foreign_port", [OTHER_VCOM, GENERIC_OTHER_PORT])
@pytest.mark.parametrize("foreign_listed", [True, False])
def test_selected_foreign_usb_parent_is_reported_even_if_probe_is_denied(tmp_path, foreign_port, foreign_listed):
    probes = TWO_PROBES if foreign_listed else f"[Errno 13] Permission denied\n{PROBES}"
    r = _detect(tmp_path, usb=f"{LSUSB}\n{GENERIC_PEER}", other_access="rw" if foreign_listed else "r",
                usb_products=[("999", TARGET, "FAKEUID0"), ("998", "MCU-Link FRDM-MCXN236", "OTHER-UID")],
                vcom_names=(foreign_port,), vcom_serial="OTHER-UID", vcom_usb="998", probes=probes)
    assert r.returncode == 3 and "READY" not in r.stdout, r.stdout
    assert all(word in _hint(r.stdout)[0] for word in ("VCOM", "OTHER-UID", "Disconnect", "FAKEUID0"))
    assert "no probe ready" not in r.stdout and "install this udev rule" not in r.stdout
    assert all(line in r.stdout for line in probes.splitlines())


def test_foreign_port_name_identifies_mismatch_without_properties_or_foreign_probe(tmp_path):
    r = _detect(tmp_path, usb=f"{LSUSB}\n{OTHER_USB}", vcom_names=(OTHER_VCOM, TARGET_VCOM),
                other_access="r", property_rc=1, probes=PROBES)
    assert r.returncode == 3, r.stdout
    assert all(word in _hint(r.stdout)[0] for word in ("OTHER-UID", "another MCU-Link", "FAKEUID0", "Disconnect"))


@pytest.mark.parametrize("products,named", [([("999", TARGET, "FAKEUID0")], True), ([], False)])
def test_foreign_port_is_reported_when_the_target_probe_is_not_listed(tmp_path, products, named):
    r = _detect(tmp_path, usb=f"{LSUSB}\n{OTHER_USB}", vcom_names=(OTHER_VCOM,), usb_products=products,
                property_rc=1, probes="No available debug probes are connected")
    assert r.returncode == 3 and "READY" not in r.stdout, r.stdout
    hint = _hint(r.stdout)[0]
    assert "another MCU-Link" in hint and "Disconnect" in hint and "()" not in hint, r.stdout
    assert ("FAKEUID0" in hint) == named
    assert "No available debug probes are connected" in r.stdout and "udev" not in r.stdout


def _stream_rule_line(out: str) -> str:
    lines = [line.strip() for line in out.splitlines() if "2fe3" in line]
    assert lines == [f"echo '{STREAM_RULE}' | sudo tee /etc/udev/rules.d/51-kws-firmware-stream.rules"], out
    return lines[0]


def test_accessible_stream_port_stays_ready(tmp_path):
    r = _detect(tmp_path, stream_name=STREAM_NAME)
    assert r.returncode == 0, r.stdout
    assert f"STREAM: {STREAM_NODE} ({STREAM_NAME})" in r.stdout.splitlines()
    assert r.stdout.splitlines()[-1] == "READY"
    assert "NOT accessible" not in r.stdout and "udev" not in r.stdout


@pytest.mark.parametrize("access", ["r", "w", ""], ids=["read-only", "write-only", "no-access"])
def test_inaccessible_stream_port_is_blocked(tmp_path, access):
    r = _detect(tmp_path, stream_name=STREAM_NAME, stream_access=access)
    assert r.returncode == 3, r.stdout
    assert f"STREAM: {STREAM_NODE} NOT accessible ({STREAM_NAME})" in r.stdout.splitlines()
    _stream_rule_line(r.stdout)
    assert any("udevadm control --reload-rules" in line and "udevadm trigger" in line
               for line in r.stdout.splitlines())
    assert "READY" not in r.stdout and "dialout" not in r.stdout
    assert "50-nxp-mcu-link.rules" not in r.stdout


def test_inaccessible_stream_skips_usermod_when_already_in_plugdev(tmp_path):
    r = _detect(tmp_path, "kwsuser adm plugdev users", stream_name=STREAM_NAME, stream_access="r")
    assert r.returncode == 3, r.stdout
    assert not [line for line in r.stdout.splitlines() if "usermod" in line], r.stdout
    assert any("already in plugdev" in line for line in r.stdout.splitlines())


def test_inaccessible_stream_adds_plugdev_when_missing(tmp_path):
    r = _detect(tmp_path, "kwsuser users", stream_name=STREAM_NAME, stream_access="")
    assert r.returncode == 3, r.stdout
    usermod = [line for line in r.stdout.splitlines() if 'sudo usermod -aG plugdev "$USER"' in line]
    assert len(usermod) == 1, r.stdout


def test_stream_by_id_with_missing_node_does_not_block(tmp_path):
    r = _detect(tmp_path, stream_name=STREAM_NAME, stream_exists=False)
    assert r.returncode == 0, r.stdout
    assert f"STREAM: {STREAM_NAME} missing" in r.stdout.splitlines()
    assert f"STREAM: {STREAM_NODE}" not in r.stdout
    assert r.stdout.splitlines()[-1] == "READY"
    assert "udev" not in r.stdout


def test_nxp_and_stream_rules_both_print_when_both_blocked(tmp_path):
    r = _detect(tmp_path, access="r", stream_name=STREAM_NAME, stream_access="")
    assert r.returncode == 3, r.stdout
    assert r.stdout.index("50-nxp-mcu-link.rules") < r.stdout.index("51-kws-firmware-stream.rules")
    assert all(rule in r.stdout for rule in RULES)
    _stream_rule_line(r.stdout)
    assert "READY" not in r.stdout
    usermod = [line for line in r.stdout.splitlines() if "usermod" in line]
    assert len(usermod) == 1, r.stdout  # one plugdev note for both rules


def test_list_failure_still_prints_the_stream_rule(tmp_path):
    output = "USB backend initialization failed\nSee backend diagnostic above"
    r = _detect(tmp_path, probes=output, probe_rc=7, stream_name=STREAM_NAME, stream_access="r")
    assert r.returncode == 3, r.stdout
    assert all(line in r.stdout for line in output.splitlines())
    hint = "BLOCKED: Check the pyocd installation and USB backend, then retry:"
    assert hint in r.stdout
    assert r.stdout.index(STREAM_RULE) < r.stdout.index(hint)
    _stream_rule_line(r.stdout)
    assert "READY" not in r.stdout and "dialout" not in r.stdout
