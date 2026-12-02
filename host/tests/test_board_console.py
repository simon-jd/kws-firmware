"""BoardTarget.close() stops the console reader before it closes the port.

pyserial's read() on a port closed by another thread fails inside os.read with a TypeError (its fd is already
None), so a reader still blocked in readline() when the port closes dies with an unhandled exception. On the board
every test's teardown did that. close() has to stop the reader and wait for it, then close the port.
"""

import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402


class _Port:
    """Stands in for serial.Serial: readline() waits up to the read timeout and fails like pyserial when the port
    was closed while it waited."""

    def __init__(self, *_args, **_kwargs):
        self.closed = False
        self.read_while_closed = 0

    def reset_input_buffer(self):
        pass

    def write(self, _data):
        pass

    def readline(self):
        time.sleep(0.02)
        if self.closed:
            self.read_while_closed += 1
            raise TypeError("'NoneType' object cannot be interpreted as an integer")
        return b""

    def close(self):
        self.closed = True


def test_close_stops_the_reader_before_closing_the_port(tmp_path, monkeypatch):
    import serial

    ports: list[_Port] = []
    monkeypatch.setattr(serial, "Serial", lambda *a, **k: ports.append(_Port()) or ports[-1])
    errors = []
    monkeypatch.setattr(threading, "excepthook", lambda args: errors.append(args.exc_value))
    board = kwsboard.BoardTarget("/dev/null", "pyocd", tmp_path)
    for i in range(5):
        con = board.attach(tmp_path / f"{i}.log")
        time.sleep(0.05)
        board.close()
        con.close()
    time.sleep(0.1)
    assert [p.read_while_closed for p in ports] == [0] * 5
    assert errors == []
