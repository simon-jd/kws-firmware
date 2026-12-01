"""Shared helpers for the twister pytest harness (tests/app, see app/sample.yaml).

The console mixes printk output (KWS R/S lines) with the shell prompt, so the
tests talk to the raw `dut` fixture instead of the `shell` fixture.
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "host"))

from kwshost.compare import R_RE, load_expected  # noqa: E402
from kwshost.results import parse_line  # noqa: E402

EXPECTED = ROOT / "app/audio/expected_results.csv"
S_RE = re.compile(r"KWS S (.*)")
KV_RE = re.compile(r"(\w+)=(-?\d+)")


def parse_s(line: str) -> dict[str, int]:
    m = S_RE.search(line)
    assert m, line
    return {k: int(v) for k, v in KV_RE.findall(m.group(1))}


class Console:
    """Line reader over the DUT console that keeps everything it has seen."""

    def __init__(self, dut):
        self.dut = dut
        self.lines: list[str] = []
        self.banner: dict = {}  # the parsed KWS V line (fw, git, ..., clip, slots)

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
            if R_RE.search(line):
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
        got = self.read_until(lambda l: S_RE.search(l) is not None, timeout)
        return parse_s(got[-1])


@pytest.fixture
def console(dut) -> Console:
    c = Console(dut)
    line = c.read_until(lambda l: "KWS V " in l, timeout=60)[-1]
    c.banner = parse_line(line)[1]
    return c


@pytest.fixture(scope="session")
def expected() -> list[dict]:
    return load_expected(EXPECTED)
