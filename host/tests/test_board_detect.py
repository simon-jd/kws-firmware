"""scripts/board-detect.sh, blocked case: the udev rule and group it prints are the ones that work on the host.

The rule is the one installed on the build host (/etc/udev/rules.d/50-nxp-mcu-link.rules): the MCU-Link USB node,
its hidraw node and its VCOM tty all go to group plugdev. The usermod line adds plugdev only, and only when the user
is not in that group yet (a new group applies to new logins, so it says so). lsusb, id and pyocd are stand-ins here
(lsusb and id on PATH, pyocd through KWS_PYOCD), so nothing opens a probe.
"""

import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DETECT = ROOT / "scripts" / "board-detect.sh"

RULES = [
    'SUBSYSTEM=="usb", ATTR{idVendor}=="1fc9", MODE="0660", GROUP="plugdev", TAG+="uaccess"',
    'KERNEL=="hidraw*", ATTRS{idVendor}=="1fc9", MODE="0660", GROUP="plugdev", TAG+="uaccess"',
    'SUBSYSTEM=="tty", ATTRS{idVendor}=="1fc9", MODE="0660", GROUP="plugdev", TAG+="uaccess"',
]
# A bus/device pair with no node under /dev/bus/usb: the USB check reports it not writable, so the script is blocked.
LSUSB = "Bus 999 Device 999: ID 1fc9:0143 NXP Semiconductors MCU-LINK FRDM-MCXN947 (r0E7) CMSIS-DAP V3.128"
PROBES = "  #   Probe/Board   Unique ID   Target\n  0   NXP Semiconductors MCU-LINK FRDM-MCXN947   FAKEUID0   mcxn947"


def _exe(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _run_blocked(tmp_path: Path, groups: str) -> subprocess.CompletedProcess:
    fake = tmp_path / "bin"
    fake.mkdir()
    _exe(fake / "lsusb", f"echo '{LSUSB}'\n")
    _exe(fake / "id", f'[ "$1" = -nG ] && echo "{groups}" && exit 0\nexec /usr/bin/id "$@"\n')
    _exe(fake / "pyocd", f"cat <<'EOF'\n{PROBES}\nEOF\n")
    env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}", KWS_PYOCD=str(fake / "pyocd"), USER="kwsuser")
    return subprocess.run(["bash", str(DETECT)], capture_output=True, text=True, env=env, timeout=120)


def _hint(out: str) -> list[str]:
    assert "BLOCKED:" in out, out
    return out[out.index("BLOCKED:"):].splitlines()


def test_blocked_hint_prints_the_installed_rule_with_plugdev(tmp_path):
    r = _run_blocked(tmp_path, "kwsuser adm plugdev users")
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
    r = _run_blocked(tmp_path, "kwsuser users")
    assert r.returncode == 3, r.stdout + r.stderr
    usermod = [line.strip() for line in _hint(r.stdout) if "usermod" in line]
    assert len(usermod) == 1, r.stdout
    cmd, _, note = usermod[0].partition("#")
    assert cmd.split() == ["sudo", "usermod", "-aG", "plugdev", '"$USER"'], usermod
    assert "log out" in note, usermod
    assert "dialout" not in r.stdout, r.stdout


def test_blocked_hint_skips_usermod_when_already_in_plugdev(tmp_path):
    r = _run_blocked(tmp_path, "kwsuser adm plugdev users")
    assert r.returncode == 3, r.stdout + r.stderr
    hint = _hint(r.stdout)
    assert not [line for line in hint if "usermod" in line], hint
    assert any("already in plugdev" in line for line in hint), hint


def test_board_detect_has_no_dialout_hint():
    """The VCOM tty is plugdev too (the rule above): no message points at dialout."""
    assert "dialout" not in DETECT.read_text()
