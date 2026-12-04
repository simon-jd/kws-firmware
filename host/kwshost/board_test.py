"""Exit status of scripts/board-test.sh.

pytest exits 0 when every collected test was skipped or deselected, so a milestone
run that checked nothing would succeed. A non-zero pytest status is kept, including
a failure mixed with skips. 5 is pytest's "no tests collected" status.

The summary is the last session footer. Pytest centres it between '=' runs
("=== 3 passed, 1 skipped in 12.34s ==="); with -q the same counts are the whole
line ("3 passed, 1 skipped in 12.34s", and "65.00s (0:01:05)" once the run
exceeds a minute). ANSI colour sequences are stripped before the line is read.
When pytest exits 0 and no footer is recognised, the run fails closed: exit 5,
and one line naming the log. A log that was not parsed did not show a passing test.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

# SGR sequences pytest writes with --color=yes (\x1b[32m, \x1b[1;33m, \x1b[0m).
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# One pytest count phrase, then ", " separated phrases. Longer nouns first so
# "errors" is not taken as "error".
_NOUN = (
    r"(?:subtests[ \t]+passed|subtests[ \t]+failed|subtests[ \t]+skipped|"
    r"passed|failed|skipped|deselected|xfailed|xpassed|"
    r"warnings|warning|errors|error)"
)
_COUNTS = rf"\d+[ \t]+{_NOUN}(?:,[ \t]+\d+[ \t]+{_NOUN})*"
# "in 12.34s" or, at a minute and beyond, "in 65.00s (0:01:05)".
_DURATION = r"in[ \t]+\d+\.\d+s(?:[ \t]+\([^)]*\))?"

# '='-decorated footer, and the -q footer (the counts are the whole line).
_DECORATED = re.compile(
    rf"^=+[ \t]+(?P<body>{_COUNTS})[ \t]+{_DURATION}[ \t]+=+[ \t]*$",
    re.MULTILINE,
)
_QUIET = re.compile(
    rf"^(?P<body>{_COUNTS})[ \t]+{_DURATION}[ \t]*$",
    re.MULTILINE,
)
_PASSED = re.compile(r"(?:^|\s)(\d+)\s+passed\b")


def _strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


def _footers(log_text: str) -> list[re.Match[str]]:
    text = _strip_ansi(log_text)
    found = [(m.start(), m) for m in _DECORATED.finditer(text)]
    found += [(m.start(), m) for m in _QUIET.finditer(text)]
    found.sort(key=lambda item: item[0])
    return [m for _, m in found]


def passed_count(log_text: str) -> int | None:
    """Passed tests in the last pytest footer, 0 when that footer names none, None when there is no footer."""
    found = _footers(log_text)
    if not found:
        return None
    m = _PASSED.search(found[-1].group("body"))
    return int(m.group(1)) if m else 0


def decide(pytest_rc: int, log_text: str, log_path: str) -> tuple[int, str | None]:
    """The status board-test.sh should exit with, and the line to print when a run passed nothing."""
    if pytest_rc != 0:
        return pytest_rc, None
    n = passed_count(log_text)
    if n is None:
        return 5, f"board-test: no pytest summary was found; see {log_path}"
    if n == 0:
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
