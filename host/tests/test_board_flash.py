"""Lines printed while flashing are not the banner of the image just programmed.

BoardTarget.boot opens the console, then flash.sh. The runner resets after each
programming step, so the image still in slot 0 boots and prints its KWS V and KWS U
lines into that console. banner() and selftest() return the first match. Those lines
are logged as notes and are not readable; the target is then reset, and the lines
from that reset's boot-start line on are the new image (host/tests/test_board_boot.py
covers lines that arrive while the reset runs).
"""

import argparse
import importlib.util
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
_BOOT = "*** Booting Zephyr OS build 41d10b597304 ***"  # the first line after a reset
_NOTE = re.compile(r"^# \d{2}:\d{2}:\d{2}\.\d{3} during flash: ")


class _Board(kwsboard.BoardTarget):
    """No serial port and no flash.sh. `flash` queues the old image; `reset` queues the new one."""

    def __init__(self, build_dir: Path, flash: bool, clip: bool | None = None):
        kw = {} if clip is None else {"clip": clip}
        super().__init__("fake", "pyocd", build_dir, flash=flash, **kw)
        self.queued: queue.Queue[str] = queue.Queue()
        self.calls: list[tuple] = []

    def attach(self, log_path: Path, baud=None, shell=True) -> kwsboard.Console:
        self.calls.append(("attach",))
        return kwsboard.Console(self.queued, lambda _data: None, log_path, shell=shell)

    def flash(self, build_dir: Path, clip: bool = False) -> None:
        self.calls.append(("flash", clip))
        for line in (_STALE_V, _STALE_U):
            self.queued.put(line)
        self.flashed = Path(build_dir)

    def reset(self) -> None:
        self.calls.append(("reset",))
        for line in (_BOOT, _NEW_V, _NEW_U):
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
        assert con.lines == [_BOOT, _NEW_V, _NEW_U]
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


class _OptGroup:
    """The addoption half of a pytest option group, on a throwaway ArgumentParser."""

    def __init__(self, parser: argparse.ArgumentParser):
        self._parser = parser
        self.helps: dict[str, str] = {}

    def addoption(self, *opts: str, **attrs) -> None:
        self._parser.add_argument(*opts, **attrs)
        text = attrs.get("help") or ""
        for opt in opts:
            self.helps[str(opt)] = text


class _OptParser:
    """getgroup/addoption shape that pytest_addoption expects. Does not start a session."""

    def __init__(self):
        self._parser = argparse.ArgumentParser(prog="board-test")

        def _error(message):
            raise SystemExit(message)

        self._parser.error = _error
        self._group = _OptGroup(self._parser)

    def getgroup(self, name, description="", after=None):
        return self._group

    def parse_args(self, argv):
        try:
            return self._parser.parse_args(list(argv))
        except SystemExit as exc:
            pytest.fail(f"{list(argv)} was rejected ({exc})")

    def help_for(self, opt: str) -> str:
        return self._group.helps.get(opt, "")


_BOARD_CONFTEST = None


def _board_conftest():
    global _BOARD_CONFTEST
    if _BOARD_CONFTEST is None:
        path = ROOT / "tests" / "board" / "conftest.py"
        spec = importlib.util.spec_from_file_location("kws_board_conftest_options", path)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        _BOARD_CONFTEST = mod
    return _BOARD_CONFTEST


def _options(argv=()):
    parser = _OptParser()
    _board_conftest().pytest_addoption(parser)
    return parser


def _wants_clip(ns) -> bool:
    """conftest's rule (the one Ctx passes to BoardTarget), applied to parsed options."""
    return _board_conftest().flash_clip_wanted(lambda opt: getattr(ns, opt.lstrip("-").replace("-", "_")))


def _flash_two(tmp_path, flash, clip=None):
    """Two boots of different images. Returns the flash() calls, clip flag included."""
    kwargs = {} if clip is None else {"clip": clip}
    board = _Board(tmp_path / "first", flash=flash, **kwargs)
    consoles = []
    try:
        consoles.append(board.boot(tmp_path / "first.log"))
        consoles.append(board.boot(tmp_path / "second.log", tmp_path / "second"))
        return [c for c in board.calls if c[0] == "flash"]
    finally:
        for con in consoles:
            con.close()


def test_default_options_program_the_clip_on_the_first_flash_only(tmp_path):
    """A session that flashes passes --clip on the first flash and not on a later one."""
    ns = _options().parse_args([])
    assert _wants_clip(ns) is True
    assert ns.no_flash is False
    assert _flash_two(tmp_path, flash=not ns.no_flash, clip=_wants_clip(ns)) == [
        ("flash", True),
        ("flash", False),
    ]


def test_constructor_default_programs_the_clip_on_the_first_flash_only(tmp_path):
    """Omitting clip= matches the option default: the first flash programs the partition."""
    assert _flash_two(tmp_path, flash=True) == [("flash", True), ("flash", False)]


def test_no_flash_clip_never_programs_the_clip(tmp_path):
    """--no-flash-clip, and clip=False, flash images without programming the partition."""
    ns = _options().parse_args(["--no-flash-clip"])
    assert _wants_clip(ns) is False
    assert _flash_two(tmp_path, flash=not ns.no_flash, clip=_wants_clip(ns)) == [
        ("flash", False),
        ("flash", False),
    ]
    assert _flash_two(tmp_path, flash=True, clip=False) == [("flash", False), ("flash", False)]


def test_no_flash_programs_nothing(tmp_path):
    """--no-flash resets only. The clip is not programmed either."""
    ns = _options().parse_args(["--no-flash"])
    assert ns.no_flash is True
    board = _Board(tmp_path / "app", flash=not ns.no_flash, clip=_wants_clip(ns))
    consoles = []
    try:
        consoles.append(board.boot(tmp_path / "boot.log"))
        consoles.append(board.boot(tmp_path / "boot2.log", tmp_path / "other"))
        assert [c[0] for c in board.calls] == ["attach", "reset", "attach", "reset"]
        assert all(c[0] != "flash" for c in board.calls)
    finally:
        for con in consoles:
            con.close()


def test_flash_clip_option_defaults():
    """Parsed defaults program the clip. --flash-clip stays accepted; its help says it is the default."""
    parser = _options()
    assert _wants_clip(parser.parse_args([])) is True
    assert parser.parse_args([]).no_flash is False
    assert _wants_clip(parser.parse_args(["--flash-clip"])) is True
    assert _wants_clip(parser.parse_args(["--no-flash-clip"])) is False
    assert "default" in parser.help_for("--flash-clip").lower()
