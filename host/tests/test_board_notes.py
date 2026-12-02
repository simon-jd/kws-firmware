"""Harness notes in the board logs name images relative to the repository and carry UTC times.

The board logs under docs/results/ are committed. A note like `# 23:35:21 flash /<home>/<checkout>/build/app-...`
put the host's checkout path into them. Notes now say `flash build/app-frdm-mcuboot`, and their time is the
host's UTC clock in the device lines' format, `# HH:MM:SS.mmm`.
"""

import queue
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402

_NOTE = re.compile(r"^# (\d{2}):(\d{2}):(\d{2})\.\d{3} ")


class _Board(kwsboard.BoardTarget):
    """No serial port and no flash.sh."""

    def __init__(self, build_dir: Path, flash: bool = True):
        super().__init__("fake", "pyocd", build_dir, flash=flash, clip=False)

    def attach(self, log_path: Path, baud=None, shell=True) -> kwsboard.Console:
        return kwsboard.Console(queue.Queue(), lambda _data: None, log_path, shell=shell)

    def flash(self, build_dir: Path, clip: bool = False) -> None:
        self.flashed = Path(build_dir)

    def reset(self) -> None:
        pass


def _notes(path: Path) -> list[str]:
    return [line for line in path.read_text().splitlines() if line.startswith("#")]


def test_flash_and_reset_notes_name_the_image_relative_to_the_repo(tmp_path):
    board = _Board(ROOT / "build" / "app-frdm-mcuboot")
    log = tmp_path / "boot.log"
    for _ in range(2):  # first boot flashes, the second only resets
        board.boot(log).close()
    notes = _notes(log)
    assert len(notes) == 2, notes
    assert notes[0].endswith(" flash build/app-frdm-mcuboot (pyocd)"), notes
    assert notes[1].endswith(" reset (pyocd), image build/app-frdm-mcuboot"), notes
    assert str(ROOT) not in log.read_text()


def test_reset_note_without_a_flash(tmp_path):
    board = _Board(ROOT / "build" / "app-frdm-mcuboot", flash=False)
    log = tmp_path / "boot.log"
    board.boot(log).close()
    notes = _notes(log)
    assert len(notes) == 1 and notes[0].endswith(" reset (pyocd), image as flashed"), notes


def test_image_outside_the_repo_keeps_its_path(tmp_path):
    board = _Board(tmp_path / "elsewhere")
    log = tmp_path / "boot.log"
    board.boot(log).close()
    assert _notes(log)[0].endswith(f" flash {tmp_path / 'elsewhere'} (pyocd)"), _notes(log)


def test_any_note_writes_repo_paths_relative(tmp_path):
    """Notes the tests write themselves (e.g. M3's `smp upgrade <image>`) get the same treatment."""
    con = kwsboard.Console(queue.Queue(), lambda _data: None, tmp_path / "n.log")
    con.note(f"smp upgrade {ROOT / 'build' / 'app-frdm-mcuboot-next'}")
    con.close()
    notes = _notes(tmp_path / "n.log")
    assert notes[0].endswith(" smp upgrade build/app-frdm-mcuboot-next"), notes


def test_note_time_is_utc(tmp_path, monkeypatch):
    """With the process in a zone far from UTC, the note's clock is still UTC."""
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    try:
        con = kwsboard.Console(queue.Queue(), lambda _data: None, tmp_path / "n.log")
        before = datetime.now(timezone.utc)
        con.note("x")
        con.close()
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()
    m = _NOTE.match((tmp_path / "n.log").read_text())
    assert m, (tmp_path / "n.log").read_text()
    noted = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
    now = before.hour * 3600 + before.minute * 60 + before.second
    assert min((noted - now) % 86400, (now - noted) % 86400) <= 5, (m.group(0), before)


# A flash.sh log of a sysbuild flash whose first west flash call hit the open "flash init timed out" error and whose
# second call worked (scripts/flash.sh run_prog). flash.sh overwrites the log on its next call (the reset after it).
FLASH_LOG = f"""\
+ timeout 600 west flash -d {ROOT}/build/app-frdm-mcuboot -r pyocd --flash-opt=-Oreset_type=hardware
-- west flash: using runner pyocd
0001453 I Loading {ROOT}/build/app-frdm-mcuboot/mcuboot/zephyr/zephyr.bin at 0x10000000 [load_cmd]
[---|---|---|---|---|---|---|---|---|----]
[0006486 C flash init timed out [__main__]
FATAL ERROR: command exited with status 1: pyocd flash -e sector -a 0x10000000 -t mcxn947 {ROOT}/build/x.bin
# flash init timed out: call 2 of 3
+ timeout 600 west flash -d {ROOT}/build/app-frdm-mcuboot -r pyocd --flash-opt=-Oreset_type=hardware
-- west flash: using runner pyocd
[========================================]
"""


def test_flash_log_notes_keep_calls_retries_and_errors():
    notes = kwsboard.flash_log_notes(FLASH_LOG)
    assert notes[0] == "2 programmer calls"
    assert [n for n in notes if "flash init timed out" in n] == [
        "[0006486 C flash init timed out [__main__]", "# flash init timed out: call 2 of 3"]
    assert len([n for n in notes if n.startswith("FATAL ERROR")]) == 1
    assert len(notes) == 4, notes


class _FlashingBoard(kwsboard.BoardTarget):
    """The real flash(); flash.sh is a stand-in (subprocess.run) that writes `log_text` to the flash log."""

    def __init__(self, build_dir: Path, flash_log: Path):
        super().__init__("fake", "pyocd", build_dir, flash=True, clip=False)
        self.flash_log = flash_log

    def attach(self, log_path: Path, baud=None, shell=True) -> kwsboard.Console:
        return kwsboard.Console(queue.Queue(), lambda _data: None, log_path, shell=shell)

    def reset(self) -> None:
        pass


def _fake_flash_sh(monkeypatch, flash_log: Path, text: str, rc: int):
    def run(args, **kw):
        flash_log.write_text(text)
        return subprocess.CompletedProcess(args, rc, stdout="flash OK (pyocd)\n" if rc == 0 else "flash FAILED\n",
                                           stderr="")
    monkeypatch.setattr(kwsboard.subprocess, "run", run)


@pytest.mark.parametrize("rc", [0, 1], ids=["retried_then_ok", "failed"])
def test_board_log_keeps_what_flash_sh_logged(tmp_path, monkeypatch, rc):
    """The retries (and on failure the error) are in the test's board log, which is kept; flash.log is not."""
    flash_log = tmp_path / "flash.log"
    _fake_flash_sh(monkeypatch, flash_log, FLASH_LOG, rc)
    board = _FlashingBoard(ROOT / "build" / "app-frdm-mcuboot", flash_log)
    log = tmp_path / "boot.log"
    if rc == 0:
        board.boot(log).close()
    else:
        with pytest.raises(RuntimeError):
            board.boot(log)
    notes = _notes(log)
    assert any(n.endswith(" flash.sh: 2 programmer calls") for n in notes), notes
    assert any(n.endswith(" flash.sh: # flash init timed out: call 2 of 3") for n in notes), notes
    assert any(" flash.sh: FATAL ERROR: " in n for n in notes), notes
    assert str(ROOT) not in log.read_text()
