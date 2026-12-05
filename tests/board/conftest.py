"""Board milestone tests (Tasks 9-13). Run with scripts/board-test.sh, or directly:

    pytest tests/board -m m0 --port auto --runner pyocd --build-dir build/app-frdm-mcuboot
    pytest tests/board -m m1 --stream-transport vcom     # path 2 over the MCU-Link VCOM (USB1 not cabled)
    pytest tests/board --qemu build/app-qemu-m33        # self-test of the harness, no board

On the board every test skips with the reason when `lsusb -d 1fc9:` finds nothing. Logs:
docs/results/<milestone>/<stamp>-<test>.log (board) or build/board-selftest/<milestone>/... (QEMU).
stamp = session start, UTC, YYYY-MM-DDTHHMMSSZ; -2, -3 when the name is taken.
"""
from __future__ import annotations

import contextlib
import csv
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from kwsboard import (  # noqa: E402
    ROOT,
    WRITE_TIMEOUT_S,
    BoardTarget,
    QemuTarget,
    default_results_dir,
    find_port,
    find_vcom,
    log_file,
    lsusb_nxp,
    milestone_name,
    session_stamp,
)

sys.path.insert(0, str(ROOT / "host"))

CDC_GLOB = "*kws-firmware_stream*"  # CDC ACM stream. The MCU-Link VCOM is find_vcom() (scripts/lib/vcom.sh).


def pytest_addoption(parser):
    g = parser.getgroup("kws board")
    g.addoption("--port", default="auto", help="console tty (auto: the MCU-Link VCOM in /dev/serial/by-id)")
    g.addoption("--baud", type=int, default=115200)
    g.addoption("--runner", default="pyocd", choices=["pyocd", "linkserver"])
    g.addoption("--build-dir", default="build/app-frdm-mcuboot", help="image under test (timer + flash clip)")
    g.addoption("--stream-build-dir", default=None, help="stream image (default: frdm-stream / qemu-m33-stream)")
    g.addoption("--stream-port", default="auto", help="host->board stream tty (auto: the CDC ACM by-id entry)")
    g.addoption("--stream-transport", default="cdc", choices=["cdc", "vcom"],
                help="board path 2: cdc (USB CDC ACM on the high-speed USB1 connector) or vcom (the fallback: the "
                     "frdm-stream-vcom image streams over the MCU-Link VCOM console UART at --stream-baud, no shell)")
    g.addoption("--stream-baud", type=int, default=921600,
                help="vcom: the stream image's console and stream rate (its devicetree current-speed)")
    g.addoption("--npu-build-dir", default=None, help="NPU variant (Task 13)")
    g.addoption("--no-flash", action="store_true", help="board: reset only, the image is already flashed")
    g.addoption("--flash-clip", action="store_true", default=True,
                help="board: program the clip with the first flash (the default)")
    g.addoption("--no-flash-clip", action="store_true",
                help="board: do not program the clip into the audio partition")
    g.addoption("--qemu", default=None, metavar="BUILD_DIR", help="self-test against a QEMU build instead")
    g.addoption("--duration", type=float, default=None, help="seconds per long run (default 600 board, 30 QEMU)")
    g.addoption("--results-dir", default=None)
    g.addoption("--attach", action="store_true",
                help="board: no flash and no reset; only the power-cycle check runs, on the image already running")


def pytest_configure(config):
    for m in ("m0", "m1", "m2", "m3", "m4"):
        config.addinivalue_line("markers", f"{m}: milestone {m[1]} test")
    config.addinivalue_line("markers", "board_only: needs the real board (skipped in the QEMU self-test)")
    config.addinivalue_line("markers", "attach: runs only with --attach (no flash, no reset)")


def flash_clip_wanted(getoption) -> bool:
    """Program the clip with the first flash: the default (--flash-clip); --no-flash-clip skips it."""
    return bool(getoption("--flash-clip")) and not getoption("--no-flash-clip")


def attach_skip_reason(attach_only: bool, attach_test: bool) -> str | None:
    """--attach runs only the tests marked attach, which neither flash nor reset; without --attach they skip."""
    if attach_only and not attach_test:
        return "--attach: only the power-cycle check runs (no flash, no reset)"
    if attach_test and not attach_only:
        return "power-cycle check: unplug and replug the board by hand, then run with --attach"
    return None


def _abs(p: str | None) -> Path | None:
    return None if p is None else (Path(p) if Path(p).is_absolute() else ROOT / p)


class Ctx:
    """Options plus the target, shared by the whole session."""

    def __init__(self, config):
        o = config.getoption
        self.qemu = o("--qemu") is not None
        self.duration = o("--duration") or (30.0 if self.qemu else 600.0)
        self.build_dir = _abs(o("--qemu")) if self.qemu else _abs(o("--build-dir"))
        # QEMU streams over its own pty; on the board, vcom shares the console tty
        self.stream_vcom = not self.qemu and o("--stream-transport") == "vcom"
        if self.qemu:
            default_stream = "build/app-qemu-m33-stream"
        else:
            default_stream = "build/app-frdm-stream-vcom" if self.stream_vcom else "build/app-frdm-stream"
        self.stream_build_dir = _abs(o("--stream-build-dir") or default_stream)
        self.npu_build_dir = _abs(o("--npu-build-dir"))
        base = o("--results-dir") or default_results_dir(self.qemu)
        self.results = _abs(base)
        self.stamp = session_stamp()
        self.skip_reason = None
        self.stream_port_opt = o("--stream-port")
        self.attach_only = bool(o("--attach"))
        if self.qemu:
            self.target = QemuTarget(self.build_dir)
            return
        usb = lsusb_nxp()
        if not usb:
            self.skip_reason = "no NXP USB device (lsusb -d 1fc9: is empty): board not connected"
            self.target = None
            return
        port = o("--port")
        if port == "auto":
            port = find_vcom()
        if port is None:
            self.skip_reason = f"NXP device present ({usb}) but no MCU-Link VCOM tty: run scripts/board-detect.sh"
            self.target = None
            return
        self.target = BoardTarget(port, o("--runner"), self.build_dir, o("--baud"), flash=not o("--no-flash"),
                                  clip=flash_clip_wanted(o), rebuild=self.npu_build_dir is None)
        if self.stream_vcom:
            self.target.consoles[self.stream_build_dir] = (o("--stream-baud"), False)

    def stream_port(self) -> str | None:
        if self.qemu:
            return self.target.stream_port
        if self.stream_vcom:
            return self.target.port
        if self.stream_port_opt != "auto":
            return self.stream_port_opt
        return find_port(CDC_GLOB)

    @contextlib.contextmanager
    def open_stream(self, port_name: str):
        """The port path 2 writes its frames to. vcom: the console's own port (same tty, already at the stream
        rate; a second open at another rate would change the line under the console), left open. Else the stream
        tty at DEFAULT_BAUD (CDC ACM and the QEMU pty ignore the line coding), closed afterwards. On QEMU it opens
        only once QEMU reads the pty (QemuTarget.wait_stream_connected)."""
        if self.stream_vcom:
            yield self.target.serial
            return
        if self.qemu:
            self.target.wait_stream_connected()  # QEMU reads its pty only after it has seen it open (kwsboard)
        import serial
        from kwshost.cli import DEFAULT_BAUD

        with serial.Serial(port_name, DEFAULT_BAUD, timeout=0.1, write_timeout=WRITE_TIMEOUT_S) as port:
            yield port


@pytest.fixture(scope="session")
def ctx(request):
    c = Ctx(request.config)
    yield c
    if c.target is not None:
        c.target.close()


@pytest.fixture(autouse=True)
def _skip_without_board(request, ctx):
    if ctx.skip_reason:
        pytest.skip(ctx.skip_reason)
    if ctx.qemu and request.node.get_closest_marker("board_only"):
        pytest.skip("needs the real board (QEMU self-test)")
    reason = attach_skip_reason(ctx.attach_only, request.node.get_closest_marker("attach") is not None)
    if reason:
        pytest.skip(reason)


@pytest.fixture
def log_path(request, ctx) -> Path:
    milestone = milestone_name(request.node.module.__name__)
    name = request.node.name.replace("[", "-").replace("]", "")
    return log_file(ctx.results, milestone, name, ctx.stamp)


@pytest.fixture
def boot(ctx, log_path):
    """boot(build_dir=None) -> Console after a fresh boot of that image (default: --build-dir / --qemu)."""
    consoles = []

    def _boot(build_dir: Path | None = None, timeout: float | None = None):
        kw = {} if timeout is None else {"timeout": timeout}
        con = ctx.target.boot(log_path, build_dir, **kw)
        consoles.append(con)
        return con

    yield _boot
    for c in consoles:
        c.close()
    ctx.target.close()


@pytest.fixture(scope="session")
def expected() -> list[dict]:
    from kwshost.compare import load_expected

    return load_expected(ROOT / "app/audio/expected_results.csv")


@pytest.fixture(scope="session")
def expected_features() -> dict[int, list[int]]:
    with open(ROOT / "app/audio/expected_features.csv") as f:
        return {int(r[0]): [int(x) for x in r[1:]] for r in csv.reader(f)}


@pytest.fixture(scope="session")
def clip_pcm() -> list[int]:
    raw = (ROOT / "app/audio/clip.bin").read_bytes()
    return [int.from_bytes(raw[i : i + 2], "little", signed=True) for i in range(0, len(raw), 2)]
