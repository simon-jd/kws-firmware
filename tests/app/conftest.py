"""Shared helpers for the twister pytest harness (tests/app, see app/sample.yaml).

The console mixes printk output (KWS R/S lines) with the shell prompt, so the
tests talk to the raw `dut` fixture instead of the `shell` fixture.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "host"))

from kwshost.compare import load_expected  # noqa: E402
from kwshost.results import parse_line  # noqa: E402

EXPECTED = ROOT / "app/audio/expected_results.csv"


def _record(line: str, typ: str) -> dict | None:
    """Dict of a valid `typ` record, or None. A malformed line of `typ` raises ValueError."""
    try:
        parsed = parse_line(line)
    except ValueError as err:
        if getattr(err, "typ", None) == typ:
            raise
        return None
    if parsed is None or parsed[0] != typ:
        return None
    return parsed[1]


class Console:
    """Line reader over the DUT console that keeps everything it has seen."""

    def __init__(self, dut):
        self.dut = dut
        self.lines: list[str] = []
        self.notes: list[str] = []
        self.banner: dict = {}  # the parsed KWS V line (fw, git, ..., clip, slots)

    def note(self, text: str) -> None:
        """A harness annotation (prefixed '#', ignored by the parsers), kept and printed.

        pytest shows the printed notes with a failing test's captured output.
        """
        n = f"# {time.strftime('%H:%M:%S')} {text}"
        self.notes.append(n)
        print(n, flush=True)

    def _take(self, line: str, typ: str) -> dict | None:
        """The `typ` record on this line, or None. A malformed one is noted and skipped."""
        try:
            return _record(line, typ)
        except ValueError:
            self.note(f"malformed KWS {typ}: {line.strip()}")
            return None

    def read_until(self, pred, timeout: float = 60.0) -> list[str]:
        """Read lines until pred(line) is true; returns the lines read (inclusive)."""
        got: list[str] = []
        end = time.time() + timeout
        while time.time() < end:
            line = self.dut.readline(timeout=max(0.1, end - time.time()), print_output=False)
            if not line:
                continue
            got.append(line)
            self.lines.append(line)
            if pred(line):
                return got
        raise TimeoutError(f"no matching line within {timeout}s (last: {got[-3:]})")

    def results(self, n: int, timeout: float = 120.0) -> list[str]:
        """The next n KWS R lines."""
        out: list[str] = []

        def pred(line: str) -> bool:
            if self._take(line, "R") is not None:
                out.append(line)
            return len(out) >= n

        self.read_until(pred, timeout)
        return out

    def command(self, cmd: str) -> None:
        self.dut.write(f"{cmd}\r\n".encode())

    def stats(self, timeout: float = 30.0) -> dict[str, int]:
        """Ask for an S line and return the first one that follows, parsed.

        It may be a periodic S line rather than the requested one: either is a
        consistent consumer-side snapshot, which is all the invariants need.
        """
        self.command("kws stats")
        got = self.read_until(lambda l: self._take(l, "S") is not None, timeout)
        rec = self._take(got[-1], "S")
        assert rec is not None
        return rec


@pytest.fixture
def console(dut) -> Console:
    c = Console(dut)
    line = c.read_until(lambda l: c._take(l, "V") is not None, timeout=60)[-1]
    banner = c._take(line, "V")
    assert banner is not None
    c.banner = banner
    return c


@pytest.fixture(scope="session")
def expected() -> list[dict]:
    return load_expected(EXPECTED)
