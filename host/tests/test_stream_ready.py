"""The harness waits until stream RX is enabled before the host writes.

The stream image prints `KWS I stream=ready` once RX is on. Bytes written
earlier sit in the tty and land in the UART ring in one burst when RX comes
on. `Console.stream_ready` and `_open_stream` both block until that line.
"""

import importlib.util
import queue
import sys
import threading
import time
from pathlib import Path

import pytest

# Loading the board module registers marks this host session does not define.
pytestmark = pytest.mark.filterwarnings("ignore:Unknown pytest.mark")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "host"))
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402

_V = "KWS V fw=0.1.0 git=be2cb6732e04 slot=0 img=confirmed clk=25000000 model=1a2b3c4d"
_I = "KWS I stream=ready"


class _ReadyQueue(queue.Queue):
    """A line queue that records when `KWS I stream=ready` is taken."""

    def __init__(self, events: list):
        super().__init__()
        self._events = events

    def get(self, block: bool = True, timeout: float | None = None) -> str:
        line = super().get(block=block, timeout=timeout)
        if _I in line:
            self._events.append("ready line consumed")
        return line


def _console(q, log_path: Path) -> kwsboard.Console:
    return kwsboard.Console(q, lambda _data: None, log_path)


def _m1():
    name = "kws_m1_input_under_test"
    if name not in sys.modules:
        path = ROOT / "tests" / "board" / "test_m1_input.py"
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        assert spec.loader is not None
        spec.loader.exec_module(mod)
    return sys.modules[name]


def test_stream_ready_returns_only_after_the_i_line(tmp_path):
    """V is not enough: stream_ready returns only once the I line has been read."""
    events = []
    q = _ReadyQueue(events)
    q.put(_V)
    con = _console(q, tmp_path / "ready.log")

    def later():
        time.sleep(0.3)
        events.append("i line queued")
        q.put("boot noise")
        q.put(_I)

    feeder = threading.Thread(target=later, daemon=True)
    feeder.start()
    try:
        con.stream_ready(2)
        events.append("returned")
    finally:
        con.close()
    feeder.join(timeout=2)
    assert events == ["i line queued", "ready line consumed", "returned"], events
    assert con.lines[0] == _V and con.lines[-1] == _I


def test_stream_ready_times_out_when_the_line_never_comes(tmp_path):
    """No I line: TimeoutError, and the message names the line that was missing."""
    q = queue.Queue()
    q.put(_V)
    q.put("*** Booting Zephyr OS build ***")
    con = _console(q, tmp_path / "timeout.log")
    try:
        with pytest.raises(TimeoutError, match="KWS I stream=ready"):
            con.stream_ready(0.3)
    finally:
        con.close()


class _StreamCtx:
    def __init__(self, build_dir: Path, port: str):
        self.stream_build_dir = build_dir
        self._port = port

    def stream_port(self) -> str:
        return self._port


def test_open_stream_returns_only_after_the_ready_line(tmp_path):
    """_open_stream does not return before the I line is consumed.

    The V line is available at once. The I line is queued only after that V
    line has been read, and only after a pause, so a return on the banner
    alone is recorded before "ready line consumed".
    """
    events = []
    q = _ReadyQueue(events)
    q.put(_V)
    img = tmp_path / "stream"
    (img / "zephyr").mkdir(parents=True)
    (img / "zephyr" / "zephyr.elf").write_bytes(b"")
    con = _console(q, tmp_path / "open.log")
    ctx = _StreamCtx(img, "/dev/pts/7")
    queued = {}

    def later():
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if any("KWS V " in line for line in list(con.lines)):
                break
            time.sleep(0.01)
        time.sleep(0.25)
        queued["t"] = time.monotonic()
        events.append("i line queued")
        q.put(_I)

    feeder = threading.Thread(target=later, daemon=True)
    feeder.start()
    try:
        opened = _m1()._open_stream(ctx, lambda build_dir: con)
        events.append("returned")
    finally:
        con.close()
    feeder.join(timeout=2)
    assert "ready line consumed" in events and "returned" in events, events
    assert events.index("ready line consumed") < events.index("returned"), events
    got, port, banner, banner_mono = opened
    assert got is con and port == "/dev/pts/7"
    assert banner["fw"] == "0.1.0" and banner["clk"] == 25000000
    assert banner_mono < queued["t"]
