"""QEMU self-test: the harness holds the stream pty open from boot and writes nothing before QEMU reads it.

QEMU's pty backend (`-chardev pty`, the stream UART on QEMU) reads the host side of the pty only after it has seen
the slave open, and it looks once a second. Frames the host writes before that wait in the tty, then reach the
guest in one burst at emulation speed, far faster than any UART: the UART ISR reads them in one long run, the
stream thread does not get to drain the 4 KB byte buffer, and the excess counts as rx_ovr (with a bad frame where
the gap is). Measured on the stream image: written right after the open, the guest saw the bytes about 975 ms
later; with the slave open 1.5 s before the write, after 5-9 ms.

So QemuTarget.boot opens the slave as soon as QEMU names it and keeps it open until close(), and Ctx.open_stream
waits until one QEMU poll period (plus margin) has passed since that open. These tests fake QEMU with a real pty
whose slave is closed, as QEMU leaves it, and check the slave the way QEMU does: the master polls POLLHUP while no
slave is open.
"""

import importlib.util
import os
import select
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from test_board_flash import _options  # noqa: E402

_spec = importlib.util.spec_from_file_location("kws_board_conftest_qemu_pty", ROOT / "tests" / "board" / "conftest.py")
conftest = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(conftest)

BANNER = b"KWS V fw=0.1.0 git=0123456789ab slot=-1 img=none clk=25000000 model=6d36665f clip=none slots=32\n"


class _FakeQemu:
    """`west build -t run` as QemuTarget.boot sees it: QEMU's pty line and the banner on stdout."""

    def __init__(self, lines: list[bytes]):
        r, w = os.pipe()
        os.write(w, b"".join(lines))
        os.close(w)
        self.stdout = os.fdopen(r, "rb")
        self.stdin = open(os.devnull, "wb")

    def wait(self, timeout=None):
        self.stdout.close()
        self.stdin.close()
        return 0

    def kill(self):
        pass


@pytest.fixture
def qemu(monkeypatch, tmp_path):
    """(pty master as QEMU holds it, slave path, build dir). The slave is closed, as QEMU leaves it."""
    master, slave = os.openpty()
    name = os.ttyname(slave)
    os.close(slave)
    lines = [f"char device redirected to {name} (label hostS0)\n".encode(), BANNER]
    monkeypatch.setattr(kwsboard.subprocess, "Popen", lambda *a, **k: _FakeQemu(lines))
    build = tmp_path / "build"
    (build / "zephyr").mkdir(parents=True)
    (build / "zephyr" / "zephyr.elf").write_bytes(b"")
    yield master, name, build
    os.close(master)


def _slave_open(master: int) -> bool:
    """QEMU's own check (chardev/char-pty.c): the master polls POLLHUP while no slave is open."""
    p = select.poll()
    p.register(master, select.POLLIN)
    return not any(ev & select.POLLHUP for _, ev in p.poll(0))


class _Config:
    def __init__(self, argv):
        self.ns = _options().parse_args(argv)

    def getoption(self, opt):
        return getattr(self.ns, opt.lstrip("-").replace("-", "_"))


def test_the_fake_qemu_pty_starts_with_no_slave_open(qemu):
    master, _, _ = qemu
    assert not _slave_open(master)


def test_boot_holds_the_stream_pty_open_until_close(qemu, tmp_path):
    master, name, build = qemu
    tgt = kwsboard.QemuTarget(build)
    con = tgt.boot(tmp_path / "boot.log", timeout=5)
    try:
        assert tgt.stream_port == name
        assert con.banner(timeout=5)["slots"] == 32  # the banner line is still there for the test
        assert _slave_open(master), "the stream pty is not open after boot: QEMU would not read it yet"
    finally:
        tgt.close()
    assert not _slave_open(master), "close() leaves the stream pty open"


def test_a_second_boot_holds_the_new_pty(qemu, tmp_path):
    master, _, build = qemu
    tgt = kwsboard.QemuTarget(build)
    tgt.boot(tmp_path / "a.log", timeout=5)
    tgt.boot(tmp_path / "b.log", timeout=5)  # boot() closes the previous run first
    try:
        assert _slave_open(master)
    finally:
        tgt.close()
    assert not _slave_open(master)


def test_open_stream_waits_one_qemu_poll_after_boot_and_keeps_the_hold(qemu, tmp_path, monkeypatch):
    master, name, build = qemu
    monkeypatch.setattr(kwsboard, "QEMU_PTY_WAIT_S", 0.3, raising=False)  # really 1.5 s; same rule
    ctx = conftest.Ctx(_Config(["--qemu", str(build)]))
    t0 = time.monotonic()
    ctx.target.boot(tmp_path / "boot.log", timeout=5)
    try:
        with ctx.open_stream(ctx.stream_port()) as port:
            waited = time.monotonic() - t0
            port.write(b"\x55\x00")
        assert waited >= 0.3, f"first write {waited:.3f} s after boot opened the pty, before QEMU's next check"
        assert os.read(master, 2) == b"\x55\x00"
        assert _slave_open(master), "closing the stream port also dropped the hold"
    finally:
        ctx.target.close()


def test_the_wait_is_one_qemu_poll_period_plus_margin():
    assert kwsboard.QEMU_PTY_WAIT_S >= 1.2  # QEMU checks once a second; a margin for a late main loop
