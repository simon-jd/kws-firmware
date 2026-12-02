"""MCU-Link VCOM auto-detection matches either letter case, and the shell scripts pick the same entry.

The by-id name is only known once the board is attached, so a probe that says MCU-LINK must be
found the same way as MCU-Link. The stream CDC ACM entry and unrelated serial devices are not
the console. Python calls scripts/lib/vcom.sh, which scripts/smp.sh and scripts/board-detect.sh
source, so the three cannot drift apart.
"""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402

UPPER = "usb-NXP_Semiconductors_MCU-LINK_FRDM-MCXN947__r0E7__CMSIS-DAP_V3.128_X-if02"
MIXED = "usb-NXP_Semiconductors_MCU-Link_FRDM-MCXN947__r0E7__CMSIS-DAP_V3.128_X-if02"
STREAM = "usb-ZEPHYR_kws-firmware_stream_0123456789ABCDEF-if00"
OTHER = "usb-FTDI_FT232R_USB_UART_A1B2C3-if00-port0"
# Product string only: the USB interface suffix (-if and digits) is missing.
NO_IF = "usb-NXP_Semiconductors_MCU-LINK_FRDM-MCXN947"

_BOARD = None


def _board_conftest():
    global _BOARD
    if _BOARD is None:
        path = ROOT / "tests" / "board" / "conftest.py"
        spec = importlib.util.spec_from_file_location("kws_board_conftest", path)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        _BOARD = mod
    return _BOARD


def _by_id(directory: Path, names: list[str]) -> dict[str, str]:
    """Symlinks named `names` under a fake by-id directory, each pointing at a file in tmp."""
    directory.mkdir(parents=True)
    files = directory.parent / f"{directory.name}-files"
    files.mkdir()
    resolved = {}
    for name in names:
        target = files / name
        target.touch()
        link = directory / name
        link.symlink_to(target.resolve())
        resolved[name] = os.path.realpath(link)
    return resolved


def _shell_vcom(by_id: Path) -> str | None:
    """scripts/lib/vcom.sh, the matcher smp.sh and board-detect.sh source, pointed at `by_id`."""
    helper = ROOT / "scripts" / "lib" / "vcom.sh"
    r = subprocess.run(
        ["bash", "-c", 'set -uo pipefail; . "$1"; kws_vcom_port "$2"', "kws_vcom_port", str(helper), str(by_id)],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    assert r.returncode == 0, r.stderr
    line = r.stdout.strip()
    return os.path.realpath(line) if line else None


@pytest.mark.parametrize("name", [UPPER, MIXED], ids=["MCU-LINK", "MCU-Link"])
def test_vcom_finder_returns_mcu_link_not_stream_or_unrelated(tmp_path, name):
    resolved = _by_id(tmp_path / "by-id", [name, STREAM, OTHER])
    found = kwsboard.find_vcom(tmp_path / "by-id")
    assert found == resolved[name]
    assert found != resolved[STREAM]
    assert found != resolved[OTHER]
    assert _shell_vcom(tmp_path / "by-id") == found


def test_vcom_finder_is_none_without_mcu_link(tmp_path):
    by_id = tmp_path / "by-id"
    _by_id(by_id, [STREAM, OTHER])
    assert kwsboard.find_vcom(by_id) is None
    assert _shell_vcom(by_id) is None


def test_vcom_requires_interface_suffix(tmp_path):
    by_id = tmp_path / "by-id"
    _by_id(by_id, [NO_IF, STREAM, OTHER])
    assert kwsboard.find_vcom(by_id) is None
    assert _shell_vcom(by_id) is None


def test_vcom_python_and_shell_agree_on_the_same_names(tmp_path):
    by_id = tmp_path / "by-id"
    resolved = _by_id(by_id, [UPPER, MIXED, STREAM, OTHER])
    found = kwsboard.find_vcom(by_id)
    assert found in (resolved[UPPER], resolved[MIXED])
    assert _shell_vcom(by_id) == found

    first, second = "usb-AAA_MCU-Link_x-if00", "usb-ZZZ_MCU-Link_x-if01"
    ordered = tmp_path / "ordered"
    resolved = _by_id(ordered, [second, first, STREAM])
    assert kwsboard.find_vcom(ordered) == resolved[first]
    assert _shell_vcom(ordered) == resolved[first]


def test_stream_finder_still_finds_the_cdc_entry(tmp_path):
    by_id = tmp_path / "by-id"
    resolved = _by_id(by_id, [UPPER, MIXED, STREAM, OTHER])
    assert kwsboard.find_port(_board_conftest().CDC_GLOB, by_id) == resolved[STREAM]


def test_one_vcom_helper_for_python_and_both_scripts():
    """smp.sh and board-detect.sh source the helper; the harness calls that function."""
    helper = (ROOT / "scripts" / "lib" / "vcom.sh").read_text()
    assert "kws_vcom_port()" in helper
    for rel in ("scripts/smp.sh", "scripts/board-detect.sh"):
        body = (ROOT / rel).read_text()
        assert ". scripts/lib/vcom.sh" in body, rel
        assert "kws_vcom_port" in body, rel
    py = (ROOT / "tests" / "board" / "kwsboard.py").read_text()
    assert "kws_vcom_port" in py and "vcom.sh" in py
    for rel in ("scripts/smp.sh", "scripts/board-detect.sh", "tests/board/kwsboard.py", "tests/board/conftest.py"):
        assert "*MCU-Link*" not in (ROOT / rel).read_text(), rel
    assert "grep -i 'mcu-link'" not in (ROOT / "scripts" / "board-detect.sh").read_text()
