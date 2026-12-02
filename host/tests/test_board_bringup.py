"""Board bring-up configuration that QEMU cannot exercise: MCUboot's own link address on the FRDM-MCXN947."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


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
