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
