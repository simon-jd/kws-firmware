"""BoardTarget.boot returns a console that reads only the boot started by its own reset.

flash.sh resets the target after programming, and that boot keeps printing while the
harness drains the console and while the reset (a pyocd subprocess, a second or more)
runs. A reset-only boot attaches to an image that is already running. In both cases the
lines queued before the reset's boot starts belong to an earlier boot: they are logged
as notes, and the first readable line is the boot-start line of the new boot (MCUboot's
`*** Using Zephyr OS build` / `*** Booting MCUboot`, or `*** Booting Zephyr OS build` for
an image without MCUboot; an MCUboot image prints that one too, when MCUboot jumps to it).
"""

import queue
import re
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402

_OLD_V = "KWS V fw=0.1.0 git=111111111111 slot=0 img=confirmed clk=150000000 model=6d36665f clip=9f9772db slots=32"
_NEW_V = "KWS V fw=0.1.0 git=222222222222 slot=0 img=confirmed clk=150000000 model=6d36665f clip=9f9772db slots=32"
_READY = "KWS I stream=ready"
_MCUBOOT = [
    " *** Using Zephyr OS build 41d10b597304 ***",
    "*** Booting MCUboot 725d63c9d5bc ***",
    "I: Starting bootloader",
    "I: Jumping to the first image slot",
]
_ZEPHYR = "*** Booting Zephyr OS build 41d10b597304 ***"


def _r(w: int) -> str:
    return (f"KWS R w={w} seq={99 + 10 * w} top=0 lbl=_silence_ score=127 t_last={1034007 + 100000 * w} "
            f"t_res={1092432 + 100000 * w} inf_us=57782 gap=0 miss=0")


_LOST_S = ("KWS S rx=300 proc=290 drop=0 lvl=5 lost=0 hwm=5 run=29 skip=0 miss=0 ram_arena=23028 stack_min=2212 "
           "rx_bad=0 rx_ovr=0 old=0 rst=0 rep_lost=4 dfirst=0 dlast=0")
_NEW_BOOT = [*_MCUBOOT, _ZEPHYR, _NEW_V, _READY, _r(0), _r(1)]
_BEFORE = re.compile(r"^# \d{2}:\d{2}:\d{2}\.\d{3} before reset: ")


def _stamp(lines):
    """(host time, line) pairs, the way the serial reader queues them: arrival time now."""
    now = time.time()
    return [(now, line) for line in lines]


class _Board(kwsboard.BoardTarget):
    """No serial port, no flash.sh. Each hook queues what the real board prints at that point."""

    def __init__(self, build_dir: Path, flash: bool = True, on_attach=(), on_flash=(), on_reset=(),
                 reset_s: float = 0.0, flash_later=(), later_s: float = 0.0):
        super().__init__("fake", "pyocd", build_dir, flash=flash, clip=False)
        self.q: queue.Queue = queue.Queue()
        self.on_attach, self.on_flash, self.on_reset = list(on_attach), list(on_flash), list(on_reset)
        self.reset_s, self.flash_later, self.later_s = reset_s, list(flash_later), later_s
        self.events: list[tuple[str, float]] = []
        self.feeder: threading.Thread | None = None

    def attach(self, log_path: Path, baud=None, shell=True) -> kwsboard.Console:
        for item in _stamp(self.on_attach):
            self.q.put(item)
        return kwsboard.Console(self.q, lambda _data: None, log_path, shell=shell)

    def flash(self, build_dir: Path, clip: bool = False) -> None:
        for item in _stamp(self.on_flash):
            self.q.put(item)
        if self.flash_later:  # the runner's boot is still printing its banner when flash.sh returns
            def later():
                time.sleep(self.later_s)
                self.events.append(("banner queued", time.time()))
                for item in _stamp(self.flash_later):
                    self.q.put(item)
            self.feeder = threading.Thread(target=later, daemon=True)
            self.feeder.start()
        self.flashed = Path(build_dir)

    def reset(self) -> None:
        self.events.append(("reset", time.time()))
        time.sleep(self.reset_s)  # the pyocd subprocess
        for item in _stamp(self.on_reset):
            self.q.put(item)


def _read_all(con, n_max=50, timeout=0.3):
    got = []
    while len(got) < n_max:
        line = con.readline(timeout)
        if line is None:
            return got
        got.append(line)
    return got


def _before_notes(log: Path) -> list[str]:
    return [ln for ln in log.read_text().splitlines() if _BEFORE.match(ln)]


def test_lines_printed_while_the_reset_runs_are_not_the_new_boot(tmp_path):
    """The runner's boot prints R lines and its stream=ready while the reset runs: notes, not readable lines.

    stream_ready() must return on the I line of the boot the reset started, not on the one the reset killed.
    """
    # flash.sh returns after the runner's boot printed its banner (as on the board); the rest of that boot
    # arrives while the reset runs
    killed_late = [_READY, _r(0), _r(1), _r(2)]
    board = _Board(tmp_path / "app", on_flash=[*_MCUBOOT, _ZEPHYR, _OLD_V], on_reset=[*killed_late, *_NEW_BOOT])
    log = tmp_path / "boot.log"
    con = board.boot(log)
    try:
        assert con.banner(timeout=2)["git"] == "222222222222"
        con.stream_ready(timeout=2)
        rest = _read_all(con)
    finally:
        con.close()
    assert con.lines == _NEW_BOOT, con.lines
    assert rest == [_r(0), _r(1)]
    notes = _before_notes(log)
    for line in killed_late:
        assert any(n.endswith(f"before reset: {line}") for n in notes), (line, notes)
    assert len(notes) == len(killed_late), notes
    assert any(n.endswith(f"during flash: {_OLD_V}") for n in log.read_text().splitlines())
    assert len(con.times) == len(con.lines)


def test_a_reset_only_boot_does_not_read_the_running_image(tmp_path):
    """No flash: lines of the image already running (here one with rep_lost=4) are notes, not this boot's."""
    running = [_r(27), _r(28), _LOST_S, _r(29)]
    board = _Board(tmp_path / "app", flash=False, on_attach=running[:2], on_reset=[*running[2:], *_NEW_BOOT])
    log = tmp_path / "boot.log"
    con = board.boot(log)
    try:
        assert con.banner(timeout=2)["git"] == "222222222222"
        _read_all(con)
    finally:
        con.close()
    assert con.lines == _NEW_BOOT, con.lines
    assert _LOST_S not in con.lines
    assert len(_before_notes(log)) == len(running)


def test_a_boot_still_printing_its_banner_is_waited_for_before_the_reset(tmp_path):
    """flash.sh returns before the runner's boot reaches its V line: boot() waits for it, then resets.

    Otherwise that boot's `*** Booting Zephyr OS build` and V line arrive during the reset, after its start time,
    and look like the start of the new boot.
    """
    board = _Board(tmp_path / "app", on_flash=_MCUBOOT, flash_later=[_ZEPHYR, _OLD_V, _r(0)], later_s=0.3,
                   on_reset=_NEW_BOOT, reset_s=0.5)
    log = tmp_path / "boot.log"
    con = board.boot(log)
    try:
        assert con.banner(timeout=2)["git"] == "222222222222"
        _read_all(con)
    finally:
        con.close()
        if board.feeder is not None:
            board.feeder.join(timeout=2)
    names = [e[0] for e in board.events]
    assert names == ["banner queued", "reset"], board.events
    assert con.lines == _NEW_BOOT, con.lines
    assert _OLD_V not in con.lines


def test_a_boot_line_cut_by_the_reset_is_kept_as_the_device_wrote_it(tmp_path):
    """A reset in the middle of a line: the boot-start text follows the cut line on the same line. That line is
    the first readable one, unchanged (the record parsers deal with the cut part)."""
    cut = "KWS R w=3 seq=129 top=5 lbl=d *** Using Zephyr OS build 41d10b597304 ***"
    board = _Board(tmp_path / "app", flash=False, on_reset=[_r(2), cut, *_NEW_BOOT[1:]])
    log = tmp_path / "boot.log"
    con = board.boot(log)
    try:
        _read_all(con)
    finally:
        con.close()
    assert con.lines == [cut, *_NEW_BOOT[1:]], con.lines
    assert con.lines[0] in log.read_text()
    assert len(_before_notes(log)) == 1


def test_no_boot_after_the_reset_reads_nothing(tmp_path):
    """The reset did not boot anything (no boot-start line): no line is readable and banner() times out; what did
    arrive is in the log as notes."""
    board = _Board(tmp_path / "app", flash=False, on_reset=[_r(5), _OLD_V])
    log = tmp_path / "boot.log"
    con = board.boot(log)
    try:
        try:
            con.banner(timeout=0.5)
        except TimeoutError:
            pass
        else:
            raise AssertionError("banner() returned without a boot after the reset")
    finally:
        con.close()
    assert con.lines == []
    assert len(_before_notes(log)) == 2


def test_a_boot_start_that_arrived_before_the_reset_is_not_the_new_boot(tmp_path):
    """No flash, and the running image booted just before attach(): its boot-start and V lines are still queued
    when the reset starts. They arrived before the reset, so they are notes; the new boot starts after it."""
    board = _Board(tmp_path / "app", flash=False, on_attach=[_ZEPHYR, _OLD_V, _r(0)], on_reset=_NEW_BOOT)
    log = tmp_path / "boot.log"
    time.sleep(0.01)
    con = board.boot(log)
    try:
        assert con.banner(timeout=2)["git"] == "222222222222"
        _read_all(con)
    finally:
        con.close()
    assert con.lines == _NEW_BOOT, con.lines
    assert len(_before_notes(log)) == 3


@pytest.mark.parametrize("later_s", [0.05, 0.6])
def test_a_runner_boot_that_starts_after_flash_returns_is_waited_for(tmp_path, later_s):
    """flash.sh returns before any line of the runner's boot is queued; the boot queued so far (slot 0's, between
    programming steps) has already printed its V line. boot() still waits for the runner's boot and its V line
    before the reset, so that boot's lines (here up to stream=ready) are notes and banner() reads the new boot."""
    slot0_boot = [*_MCUBOOT, _ZEPHYR, _OLD_V, _r(0)]
    killed = [*_MCUBOOT, _ZEPHYR, _OLD_V, _READY, _r(0)]
    board = _Board(tmp_path / "app", on_flash=slot0_boot, flash_later=killed, later_s=later_s,
                   on_reset=_NEW_BOOT, reset_s=0.5)
    log = tmp_path / "boot.log"
    con = board.boot(log)
    try:
        assert con.banner(timeout=2)["git"] == "222222222222"
        con.stream_ready(timeout=2)
        _read_all(con)
    finally:
        con.close()
        if board.feeder is not None:
            board.feeder.join(timeout=2)
    assert [e[0] for e in board.events] == ["banner queued", "reset"], board.events
    assert con.lines == _NEW_BOOT, con.lines
    during = [ln for ln in log.read_text().splitlines() if " during flash: " in ln]
    assert len(during) == len(slot0_boot) + len(killed), during


def test_after_a_flash_the_reset_waits_for_a_late_runner_boot(tmp_path):
    """Everything queued during the flash is a finished boot: boot() still listens for LATE_BOOT_S before the
    reset (a runner's boot may not have printed yet), and then resets."""
    board = _Board(tmp_path / "app", on_flash=[*_MCUBOOT, _ZEPHYR, _OLD_V, _r(0)], on_reset=_NEW_BOOT)
    log = tmp_path / "boot.log"
    t0 = time.time()
    con = board.boot(log)
    try:
        assert con.banner(timeout=2)["git"] == "222222222222"
    finally:
        con.close()
    waited = board.events[0][1] - t0
    assert board.events[0][0] == "reset"
    assert kwsboard.LATE_BOOT_S <= waited < kwsboard.LATE_BOOT_S + 1.0, waited
