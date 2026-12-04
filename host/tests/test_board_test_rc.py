"""scripts/board-test.sh must not exit 0 when pytest passed nothing.

"3 passed, 1 skipped" keeps pytest's status. "4 skipped" (pytest itself exits 0)
becomes 5. "1 failed, 3 skipped" keeps pytest's non-zero status.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from kwshost.board_test import decide

ROOT = Path(__file__).resolve().parents[2]

_PASS = "================= 3 passed, 1 skipped, 17 deselected in 50.06s ================="
_SKIP = "============================== 4 skipped in 0.50s =============================="
_FAIL = "========================= 1 failed, 3 skipped in 2.00s ========================="
_DESELECT = "============================= 5 deselected in 0.02s ============================="


def _message(log: str) -> str:
    return f"board-test: no test passed (all skipped or deselected); see {log}"


def _no_summary(log: str) -> str:
    return f"board-test: no pytest summary was found; see {log}"


# pytest -q: the footer is the whole line, with no '=' runs.
_QUIET_SKIP = "1 skipped in 0.00s"
_QUIET_PASS = "3 passed in 65.00s (0:01:05)"
# --color=yes: SGR sequences. A leading one hides the '=' footer from a parser that
# does not strip them; sequences inside the counts hide the "N passed" words.
_COLOR_SKIP = (
    "\x1b[33m============================== 1 skipped in 0.01s ==============================\x1b[0m"
)
_COLOR_PASS = "======== \x1b[32m\x1b[1m3 passed\x1b[0m, \x1b[33m1 skipped\x1b[0m in 1.20s ========"


def test_three_passed_keeps_a_zero_status():
    code, msg = decide(0, f"SKIPPED [1] tests/board/test_m0_boot.py: power cycle\n{_PASS}\n", "build/logs/board-m0.log")
    assert (code, msg) == (0, None)


def test_all_skipped_is_exit_5():
    log = "build/logs/board-m3.log"
    code, msg = decide(0, _SKIP + "\n", log)
    assert (code, msg) == (5, _message(log))


def test_a_failure_keeps_pytests_status():
    code, msg = decide(1, _FAIL + "\n", "build/logs/board-m3.log")
    assert (code, msg) == (1, None)


def test_all_deselected_with_a_zero_status_is_exit_5():
    log = "build/logs/board-m0.log"
    assert decide(0, _DESELECT + "\n", log) == (5, _message(log))
    assert decide(5, _DESELECT + "\n", log) == (5, None)


def test_quiet_all_skipped_is_exit_5():
    log = "build/logs/board-m0.log"
    code, msg = decide(0, f"s                                                                    [100%]\n{_QUIET_SKIP}\n", log)
    assert (code, msg) == (5, _message(log))


def test_quiet_passed_keeps_a_zero_status():
    code, msg = decide(0, f".s.                                                                  [100%]\n{_QUIET_PASS}\n", "build/logs/board-m0.log")
    assert (code, msg) == (0, None)


def test_coloured_all_skipped_is_exit_5():
    log = "build/logs/board-m3.log"
    code, msg = decide(0, _COLOR_SKIP + "\n", log)
    assert (code, msg) == (5, _message(log))


def test_coloured_passed_keeps_a_zero_status():
    code, msg = decide(0, _COLOR_PASS + "\n", "build/logs/board-m0.log")
    assert (code, msg) == (0, None)


def test_no_summary_with_a_zero_status_is_exit_5():
    log = "build/logs/board-m0.log"
    text = "============================= test session starts ==============================\ncollected 4 items\n"
    code, msg = decide(0, text, log)
    assert (code, msg) == (5, _no_summary(log))


def test_a_nonzero_status_without_a_summary_is_kept():
    code, msg = decide(2, "interrupted before the summary\n", "build/logs/board-m0.log")
    assert (code, msg) == (2, None)


def _shell(rc: int, summary: str, log: Path) -> subprocess.CompletedProcess[str]:
    log.write_text(summary + "\n")
    return subprocess.run(
        ["bash", "-c", '. scripts/board-test.sh; kws_board_test_rc "$1" "$2"', "board-test", str(rc), str(log)],
        cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
    )


def test_board_test_sh_uses_the_same_rule(tmp_path):
    passed = _shell(0, _PASS, tmp_path / "pass.log")
    assert passed.returncode == 0 and passed.stdout == "", passed.stderr
    skipped = _shell(0, _SKIP, tmp_path / "skip.log")
    assert skipped.returncode == 5, skipped.stderr
    assert skipped.stdout == _message(str(tmp_path / "skip.log")) + "\n"
    failed = _shell(1, _FAIL, tmp_path / "fail.log")
    assert failed.returncode == 1 and failed.stdout == "", failed.stderr
    quiet = _shell(0, _QUIET_SKIP, tmp_path / "quiet.log")
    assert quiet.returncode == 5, quiet.stderr
    assert quiet.stdout == _message(str(tmp_path / "quiet.log")) + "\n"
    missing = _shell(0, "collected 4 items", tmp_path / "nosummary.log")
    assert missing.returncode == 5, missing.stderr
    assert missing.stdout == _no_summary(str(tmp_path / "nosummary.log")) + "\n"
