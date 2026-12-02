"""Harness notes in the board logs name images relative to the repository and carry UTC times.

The board logs under docs/results/ are committed. A note like `# 23:35:21 flash /<home>/<checkout>/build/app-...`
put the host's checkout path into them. Notes now say `flash build/app-frdm-mcuboot`, and their time is the
host's UTC clock in the device lines' format, `# HH:MM:SS.mmm`.
"""

import queue
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402

_NOTE = re.compile(r"^# (\d{2}):(\d{2}):(\d{2})\.\d{3} ")


class _Board(kwsboard.BoardTarget):
    """No serial port and no flash.sh."""

    def __init__(self, build_dir: Path, flash: bool = True):
        super().__init__("fake", "pyocd", build_dir, flash=flash, clip=False)

    def attach(self, log_path: Path) -> kwsboard.Console:
        return kwsboard.Console(queue.Queue(), lambda _data: None, log_path)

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
