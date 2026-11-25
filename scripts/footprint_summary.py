"""Summarise build/logs/footprint-{rom,ram}.log (west rom_report/ram_report trees).

    python scripts/footprint_summary.py [min bytes]

Prints depth <= 2 entries and the largest named symbols, sizes in bytes.
"""
import re
import sys
from pathlib import Path

ANSI = re.compile(r"\x1b\[[0-9;]*m")
LINE = re.compile(r"^(?P<tree>[│ ├└─]*)(?P<name>\S.*?)\s+(?P<size>\d+)\s+(?P<pct>[\d.]+)%")


def parse(path):
    for raw in Path(path).read_text(errors="replace").splitlines():
        m = LINE.match(ANSI.sub("", raw))
        if m:
            depth = len(m["tree"]) // 4
            yield depth, m["name"], int(m["size"])


def main():
    floor = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    for kind in ("rom", "ram"):
        rows = list(parse(f"build/logs/footprint-{kind}.log"))
        print(f"== {kind}")
        for depth, name, size in rows:
            if depth <= 2 and size >= floor:
                print(f"{'  ' * depth}{name:<60} {size:>8}")
        leaves = sorted((r for r in rows if r[0] >= 3), key=lambda r: -r[2])[:12]
        print(f"-- largest {kind} symbols")
        for _, name, size in leaves:
            print(f"  {name[:60]:<60} {size:>8}")


main()
