"""Exit status of scripts/board-test.sh.

pytest exits 0 when every collected test was skipped or deselected, so a milestone
run that checked nothing would succeed. A non-zero pytest status is kept, including
a failure mixed with skips. 5 is pytest's "no tests collected" status.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

# The session footer, not the "short test summary info" banner. Pytest centres the
# counts between '=' runs: "=== 3 passed, 1 skipped in 12.34s ===".
_FOOTER = re.compile(
    r"^=+\s+(?P<body>.+?)\s+in\s+\d+\.\d+s(?:\s+\([^)]*\))?\s+=+\s*$",
    re.MULTILINE,
)
_PASSED = re.compile(r"(?:^|\s)(\d+)\s+passed\b")


def passed_count(log_text: str) -> int | None:
    """Passed tests in the last pytest footer, 0 when that footer names none, None when there is no footer."""
    found = list(_FOOTER.finditer(log_text))
    if not found:
        return None
    m = _PASSED.search(found[-1].group("body"))
    return int(m.group(1)) if m else 0


def decide(pytest_rc: int, log_text: str, log_path: str) -> tuple[int, str | None]:
    """The status board-test.sh should exit with, and the line to print when a run passed nothing."""
    if pytest_rc != 0:
        return pytest_rc, None
    if passed_count(log_text) == 0:
        return 5, f"board-test: no test passed (all skipped or deselected); see {log_path}"
    return 0, None


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: python -m kwshost.board_test <pytest-rc> <log>", file=sys.stderr)
        return 2
    rc = int(argv[1])
    path = argv[2]
    code, msg = decide(rc, Path(path).read_text(errors="replace"), path)
    if msg:
        print(msg)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
