"""Board bring-up configuration that QEMU cannot exercise: MCUboot's own link address on the FRDM-MCXN947, and the
pyocd command lines in the board scripts against the pinned pyocd."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PYOCD = Path(sys.executable).parent / "pyocd"


def _strip_comments(dts: str) -> str:
    dts = re.sub(r"/\*.*?\*/", "", dts, flags=re.S)
    return re.sub(r"//[^\n]*", "", dts)


def test_mcuboot_overlay_links_mcuboot_at_the_boot_partition():
    """app/sysbuild/mcuboot.overlay replaces MCUboot's default app.overlay (sysbuild passes it as DTC_OVERLAY_FILE),
    and that default is what sets zephyr,code-partition = &boot_partition. Without it MCUboot inherits the board's
    &slot0_partition, links at the slot 0 address and is overwritten there by the signed application."""
    text = _strip_comments((ROOT / "app/sysbuild/mcuboot.overlay").read_text())
    chosen = re.findall(r"chosen\s*\{([^}]*)\}", text)
    parts = [m for c in chosen for m in re.findall(r"zephyr,code-partition\s*=\s*&(\w+)\s*;", c)]
    assert parts == ["boot_partition"], parts


_PYOCD_CALL = re.compile(r'(?:(?<![\w/-])pyocd|"\$pyocd_bin")[ \t]+(list|flash|reset|erase|commander|gdbserver|load)\b'
                         r'([^;|&\n]*)')


def _pyocd_calls():
    for path in sorted([*ROOT.glob("scripts/*.sh"), *ROOT.glob("scripts/lib/*.sh")]):
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            for m in _PYOCD_CALL.finditer(line):
                opts = re.findall(r"(?<!\S)(--?[A-Za-z][\w-]*)", m.group(2))
                yield f"{path.relative_to(ROOT)}:{n}", m.group(1), opts


def test_board_scripts_call_pyocd_with_options_it_accepts():
    """Every option a board script passes to a pyocd subcommand appears in that subcommand's --help of the pinned
    pyocd (docs/versions.md). An unknown option makes pyocd exit 2 before it looks for the probe."""
    if not PYOCD.exists():
        pytest.skip(f"no pyocd next to {sys.executable}")
    calls = list(_pyocd_calls())
    assert any(sub == "list" for _, sub, _ in calls), "board-detect.sh no longer lists probes with pyocd?"
    helps: dict[str, str] = {}
    bad = []
    for where, sub, opts in calls:
        if sub not in helps:
            r = subprocess.run([str(PYOCD), sub, "--help"], capture_output=True, text=True, timeout=60)
            assert r.returncode == 0, (sub, r.stderr[-300:])
            helps[sub] = r.stdout
        for opt in opts:
            if not re.search(rf"(?<![\w-]){re.escape(opt)}(?![\w-])", helps[sub]):
                bad.append(f"{where}: pyocd {sub} {opt}")
    assert not bad, bad
