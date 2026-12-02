"""Lines printed while flashing are not the banner of the image just programmed.

BoardTarget.boot opens the console, then flash.sh. The runner resets after each
programming step, so the image still in slot 0 boots and prints its KWS V and KWS U
lines into that console. banner() and selftest() return the first match. Those lines
are logged as notes and are not readable; the target is then reset, and the lines
after that reset are the new image.
"""

import queue
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402

# Copied from host/tests/test_results.py (the V and U lines the parsers accept).
_NEW_V = "KWS V fw=0.1.0 git=be2cb6732e04 slot=0 img=confirmed clk=150000000 model=1a2b3c4d"
_NEW_U = "KWS U st=pass checked=30 bad=0 first_bad_w=-1 got=0 want=0 act=confirmed err=0"
# The image an earlier upgrade left in slot 0. Same shape, different firmware and verdict.
_STALE_V = "KWS V fw=0.1.1 git=be2cb6732e04 slot=0 img=confirmed clk=150000000 model=1a2b3c4d"
_STALE_U = "KWS U st=pass checked=11 bad=0 first_bad_w=-1 got=0 want=0 act=none err=0"
_NOTE = re.compile(r"^# \d{2}:\d{2}:\d{2} during flash: ")


class _Board(kwsboard.BoardTarget):
    """No serial port and no flash.sh. `flash` queues the old image; `reset` queues the new one."""

    def __init__(self, build_dir: Path, flash: bool):
        super().__init__("fake", "pyocd", build_dir, flash=flash)
        self.queued: queue.Queue[str] = queue.Queue()
        self.calls: list[tuple] = []

    def attach(self, log_path: Path) -> kwsboard.Console:
        self.calls.append(("attach",))
        return kwsboard.Console(self.queued, lambda _data: None, log_path)

    def flash(self, build_dir: Path, clip: bool = False) -> None:
        self.calls.append(("flash", clip))
        for line in (_STALE_V, _STALE_U):
            self.queued.put(line)
        self.flashed = Path(build_dir)

    def reset(self) -> None:
        self.calls.append(("reset",))
        for line in (_NEW_V, _NEW_U):
            self.queued.put(line)


def test_lines_printed_while_flashing_are_not_the_banner(tmp_path):
    """After flash, banner() and selftest() are the new image; the old lines are notes."""
    board = _Board(tmp_path / "app", flash=True)
    board.clip_pending = True
    log = tmp_path / "boot.log"
    con = board.boot(log)
    try:
        v = con.banner(timeout=2)
        assert v["fw"] == "0.1.0", v
        assert v["git"] == "be2cb6732e04" and v["slot"] == 0 and v["img"] == "confirmed", v
        u = con.selftest(timeout=2, poll=1)
        assert (u["st"], u["checked"], u["act"]) == ("pass", 30, "confirmed"), u
        assert con.lines == [_NEW_V, _NEW_U]
        assert _STALE_V not in con.lines and _STALE_U not in con.lines
        logged = log.read_text().splitlines()
        for stale in (_STALE_V, _STALE_U):
            notes = [ln for ln in logged if stale in ln]
            assert notes, stale
            assert all(_NOTE.match(ln) for ln in notes), notes
        assert [c[0] for c in board.calls] == ["attach", "flash", "reset"]
        assert board.calls.count(("reset",)) == 1
        assert board.calls.index(("flash", True)) < board.calls.index(("reset",))
        assert board.clip_pending is False
    finally:
        con.close()


@pytest.mark.parametrize("flash,already", [(False, False), (True, True)],
                         ids=["flash_disabled", "already_flashed"])
def test_boot_without_a_flash_only_resets(tmp_path, flash, already):
    """flash=False, and an image already programmed, each reset once and do not flash."""
    board = _Board(tmp_path / "app", flash=flash)
    if already:
        board.flashed = board.build_dir
    con = board.boot(tmp_path / "boot.log")
    try:
        assert [c[0] for c in board.calls] == ["attach", "reset"]
        assert board.calls.count(("reset",)) == 1
        assert all(c[0] != "flash" for c in board.calls)
    finally:
        con.close()
