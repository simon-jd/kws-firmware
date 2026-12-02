"""Path 2 over the MCU-Link VCOM (`--stream-transport vcom`), the fallback when the high-speed USB1 connector that
carries the CDC ACM stream is not cabled.

The frdm-stream-vcom image reads the stream from the console UART at 921600 Bd and has no shell. So the harness
opens that image's console at the stream rate, writes the frames through the console's own port (a second open at
the CDC rate would change the line rate under the console), and never sends a shell command: the bytes would reach
the stream decoder. With no `kws stats`, the S line that counts every frame sent comes from the periodic S lines:
the firmware prints one every few results, so the harness continues the stream one stride at a time, waiting after
each, until an S line counts every frame it sent.
"""

import ast
import importlib.util
import queue
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from test_board_flash import _options  # noqa: E402

from kwshost.constants import STRIDE_FRAMES, WINDOW_FRAMES  # noqa: E402

_spec = importlib.util.spec_from_file_location("kws_board_conftest_vcom", ROOT / "tests" / "board" / "conftest.py")
conftest = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(conftest)

STATS_EVERY = 10  # app/Kconfig KWS_STATS_EVERY default: one S line per 10 results


# --- options and Ctx ---------------------------------------------------------------------------------------------

def test_stream_transport_option():
    assert _options().parse_args([]).stream_transport == "cdc"
    assert _options().parse_args(["--stream-transport", "vcom"]).stream_transport == "vcom"
    assert _options().parse_args([]).stream_baud == 921600
    assert _options().parse_args(["--stream-baud", "1000000"]).stream_baud == 1000000
    with pytest.raises(BaseException):
        _options()._parser.parse_args(["--stream-transport", "usb"])


class _Config:
    def __init__(self, argv):
        self.ns = _options().parse_args(argv)

    def getoption(self, opt):
        return getattr(self.ns, opt.lstrip("-").replace("-", "_"))


@pytest.fixture
def board_present(monkeypatch):
    """An NXP device and its VCOM, no probe touched; find_port (the CDC glob) finds the CDC tty."""
    monkeypatch.setattr(conftest, "lsusb_nxp", lambda: "Bus 001 Device 009: ID 1fc9:0143 NXP MCU-LINK")
    monkeypatch.setattr(conftest, "find_vcom", lambda: "/dev/ttyACM0")
    monkeypatch.setattr(conftest, "find_port", lambda pattern: "/dev/ttyACM1")


def test_vcom_transport_streams_on_the_console_tty(board_present):
    ctx = conftest.Ctx(_Config(["--stream-transport", "vcom"]))
    assert ctx.stream_vcom is True
    assert ctx.stream_build_dir == ROOT / "build/app-frdm-stream-vcom"
    assert ctx.stream_port() == "/dev/ttyACM0" == ctx.target.port
    # the stream image's console runs at the stream rate and has no shell; the timer image keeps its console
    assert ctx.target.console_of(ctx.stream_build_dir) == (921600, False)
    assert ctx.target.console_of(ctx.build_dir) == (115200, True)


def test_vcom_stream_rate_follows_the_option(board_present):
    ctx = conftest.Ctx(_Config(["--stream-transport", "vcom", "--stream-baud", "1500000",
                                "--stream-build-dir", "build/app-frdm-stream-vcom-1500000"]))
    assert ctx.stream_build_dir == ROOT / "build/app-frdm-stream-vcom-1500000"
    assert ctx.target.console_of(ctx.stream_build_dir) == (1500000, False)


def test_cdc_transport_is_unchanged(board_present):
    ctx = conftest.Ctx(_Config([]))
    assert ctx.stream_vcom is False
    assert ctx.stream_build_dir == ROOT / "build/app-frdm-stream"
    assert ctx.stream_port() == "/dev/ttyACM1"
    assert ctx.target.console_of(ctx.stream_build_dir) == (115200, True)


def test_qemu_ignores_the_board_transport(monkeypatch):
    monkeypatch.setattr(conftest, "QemuTarget", lambda build_dir: type("Q", (), {"stream_port": "/dev/pts/9"})())
    ctx = conftest.Ctx(_Config(["--qemu", "build/app-qemu-m33", "--stream-transport", "vcom"]))
    assert ctx.stream_vcom is False
    assert ctx.stream_build_dir == ROOT / "build/app-qemu-m33-stream"
    assert ctx.stream_port() == "/dev/pts/9"


class _Port:
    """serial.Serial stand-in: records how it was opened, written and closed."""

    opened: list = []

    def __init__(self, port, baud, **kw):
        self.port, self.baud, self.kw = port, baud, kw
        self.data = b""
        self.closed = False
        _Port.opened.append(self)

    def reset_input_buffer(self):
        pass

    def readline(self):
        time.sleep(0.01)
        return b""

    def write(self, data):
        self.data += data
        return len(data)

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


@pytest.fixture
def fake_serial(monkeypatch):
    import serial

    _Port.opened = []
    monkeypatch.setattr(serial, "Serial", lambda port, baud, **kw: _Port(port, baud, **kw))
    return _Port


def test_vcom_stream_writes_through_the_console_port(board_present, fake_serial, tmp_path):
    ctx = conftest.Ctx(_Config(["--stream-transport", "vcom"]))
    con = ctx.target.attach(tmp_path / "c.log", baud=921600, shell=False)
    try:
        console_port = ctx.target.serial
        assert (console_port.port, console_port.baud) == ("/dev/ttyACM0", 921600)
        # The frames go through this port: a write the probe does not take must fail, not hang the session.
        assert console_port.kw.get("write_timeout") == kwsboard.WRITE_TIMEOUT_S
        with ctx.open_stream(ctx.stream_port()) as port:
            assert port is console_port
            port.write(b"\x00frame\x00")
        assert not console_port.closed  # the console keeps reading after the stream
        assert len(fake_serial.opened) == 1  # no second open of the tty
        assert console_port.data == b"\x00frame\x00"
    finally:
        ctx.target.close()
        con.close()


def test_cdc_stream_opens_its_own_port(board_present, fake_serial):
    ctx = conftest.Ctx(_Config([]))
    with ctx.open_stream("/dev/ttyACM1") as port:
        assert (port.port, port.baud) == ("/dev/ttyACM1", 1_000_000)
        assert port.kw.get("write_timeout") == kwsboard.WRITE_TIMEOUT_S
    assert port.closed


# --- BoardTarget and Console ---------------------------------------------------------------------------------------

class _Board(kwsboard.BoardTarget):
    """Records how boot() opens the console; no serial port, no flash.sh."""

    def __init__(self, build_dir):
        super().__init__("fake", "pyocd", build_dir, flash=True)
        self.attached: list[tuple] = []

    def attach(self, log_path, baud=None, shell=True):
        self.attached.append((baud, shell))
        return kwsboard.Console(queue.Queue(), lambda _d: None, log_path, shell=shell)

    def flash(self, build_dir, clip=False):
        self.flashed = Path(build_dir)

    def reset(self):
        pass


def test_boot_opens_each_image_console_at_its_rate(tmp_path):
    board = _Board(tmp_path / "app")
    stream = tmp_path / "app-frdm-stream-vcom"
    board.consoles[stream] = (921600, False)
    c1 = board.boot(tmp_path / "1.log")
    c2 = board.boot(tmp_path / "2.log", stream)
    c3 = board.boot(tmp_path / "3.log")
    try:
        assert board.attached == [(115200, True), (921600, False), (115200, True)]
        assert (c1.shell, c2.shell, c3.shell) == (True, False, True)
    finally:
        for c in (c1, c2, c3):
            c.close()


def test_attach_opens_the_port_at_the_given_rate(fake_serial, tmp_path):
    board = kwsboard.BoardTarget("/dev/ttyACM0", "pyocd", tmp_path, 115200)
    con = board.attach(tmp_path / "a.log", baud=921600, shell=False)
    try:
        assert fake_serial.opened[-1].baud == 921600 and con.shell is False
    finally:
        board.close()
        con.close()
    con = board.attach(tmp_path / "b.log")
    try:
        assert fake_serial.opened[-1].baud == 115200 and con.shell is True
    finally:
        board.close()
        con.close()


def test_no_shell_command_reaches_a_shell_less_console(tmp_path):
    written = []
    con = kwsboard.Console(queue.Queue(), written.append, tmp_path / "c.log", shell=False)
    try:
        for call in (lambda: con.command("kws stats"), lambda: con.stats(timeout=0.1),
                     lambda: con.version(timeout=0.2, poll=0.1)):
            with pytest.raises(RuntimeError, match="no shell"):
                call()
        assert written == []
    finally:
        con.close()


# --- the S line after the last frame, with no shell ----------------------------------------------------------------

def test_stats_every_mirrors_the_firmware_default():
    """kwsboard.KWS_STATS_EVERY is app/Kconfig's KWS_STATS_EVERY default, and no build overrides it."""
    import re

    kconfig = (ROOT / "app" / "Kconfig").read_text()
    m = re.search(r"config KWS_STATS_EVERY\n(?:\t.*\n)*?\tdefault (\d+)\n", kconfig)
    assert m and int(m.group(1)) == kwsboard.KWS_STATS_EVERY == STATS_EVERY
    for conf in [*(ROOT / "app").glob("*.conf"), *(ROOT / "app" / "boards").glob("*.conf")]:
        assert "KWS_STATS_EVERY" not in conf.read_text(), conf


def _s_line(rx, proc, drop=0, lvl=0, run=0):
    return (f"KWS S rx={rx} proc={proc} drop={drop} lvl={lvl} lost=0 hwm=3 run={run} skip=0 miss=0 ram_arena=23028 "
            f"stack_min=2000 rx_bad=0 rx_ovr=0 old=0 rst=0 rep_lost=0 dfirst=0 dlast=0")


class _Device:
    """The stream image's printing for one session from seq 0, in order: one R line per window (the first ends at
    seq WINDOW_FRAMES - 1, then every STRIDE_FRAMES), and one S line after every STATS_EVERY-th result. Frames are
    processed as they arrive. The first `lose` frames are lost in transport (sent, never received). Also the
    sender: `seq` is the next seq, send_pcm() sends whole frames."""

    def __init__(self, q, lose=0):
        self.q, self.lose = q, lose
        self.seq = self.rx = self.results = 0
        self.sends: list[int] = []

    def send_pcm(self, pcm):
        n = len(pcm) // 160
        self.sends.append(n)
        for _ in range(n):
            seq = self.seq
            self.seq += 1
            if self.lose:
                self.lose -= 1
                continue
            self.rx += 1
            if seq + 1 >= WINDOW_FRAMES and (seq + 1 - WINDOW_FRAMES) % STRIDE_FRAMES == 0:
                self.results += 1
                self.q.put(f"KWS R w={self.results - 1} seq={seq} top=0 lbl=_silence_ score=127 t_last=1 t_res=2 "
                           "inf_us=57800 gap=0 miss=0")
                if self.results % STATS_EVERY == 0:
                    self.q.put(_s_line(self.rx, self.rx, run=self.results))
        return type("St", (), {"frames": n})()


def _pcm_for(seq, n):
    return [0] * (160 * n)


def _console(tmp_path, q):
    return kwsboard.Console(q, lambda _d: None, tmp_path / "s.log", shell=False)


@pytest.mark.parametrize("n,padded", [
    (WINDOW_FRAMES + (STATS_EVERY - 1) * STRIDE_FRAMES, 0),       # the last frame brought an S line
    (600, 9 * STRIDE_FRAMES),                                     # the newest S line is one result older
    (60_000, 9 * STRIDE_FRAMES),
    (605, 5 + 8 * STRIDE_FRAMES),                                 # ends inside a window
    (WINDOW_FRAMES + (STATS_EVERY - 1) * STRIDE_FRAMES + 1, 9 + 9 * STRIDE_FRAMES),
])
def test_continues_the_stream_until_its_last_frame_brings_an_s_line(tmp_path, n, padded):
    q = queue.Queue()
    dev = _Device(q)
    dev.send_pcm(_pcm_for(0, n))
    con = _console(tmp_path, q)
    try:
        s, pad = kwsboard.stats_without_shell(con, dev, _pcm_for, sent=n, quiet_s=0.05)
        assert pad == padded and dev.sends[1:] == ([padded] if padded else [])  # one round: no frame to spare
        assert s["rx"] == s["proc"] == n + pad == dev.seq
        assert s["lvl"] == 0
    finally:
        con.close()


def test_any_stream_length_takes_one_round(tmp_path):
    for n in range(WINDOW_FRAMES + STATS_EVERY * STRIDE_FRAMES, WINDOW_FRAMES + 3 * STATS_EVERY * STRIDE_FRAMES):
        q = queue.Queue()
        dev = _Device(q)
        dev.send_pcm(_pcm_for(0, n))
        con = _console(tmp_path, q)
        try:
            s, pad = kwsboard.stats_without_shell(con, dev, _pcm_for, sent=n, quiet_s=0.001)
            assert len(dev.sends) <= 2 and 0 <= pad < STATS_EVERY * STRIDE_FRAMES, (n, dev.sends)
            assert s["rx"] == n + pad, n
        finally:
            con.close()


def test_counts_results_from_boot_before_the_first_s_line(tmp_path):
    """A stream that never got to an S line (e.g. a blast that starves the inference thread): the R lines since the
    banner, which the console read before, place the first S line."""
    q = queue.Queue()
    dev = _Device(q)
    con = _console(tmp_path, q)
    try:
        q.put("KWS V fw=0.1.0 git=be2cb6732e04 slot=-1 img=none clk=150000000 model=1a2b3c4d clip=none slots=32")
        dev.send_pcm(_pcm_for(0, 145))  # windows at seq 99, 109, ..., 139: 5 results, no S line
        con.collect(0.05)
        assert con.lines[0].startswith("KWS V") and sum(1 for ln in con.lines if ln.startswith("KWS R")) == 5
        s, pad = kwsboard.stats_without_shell(con, dev, _pcm_for, sent=145, quiet_s=0.02, max_rounds=1)
        assert dev.sends == [145, 45] and pad == 45  # to seq 149, then 4 more windows: the 10th result at seq 189
        assert s is not None and s["rx"] == 190 and s["lvl"] == 0
    finally:
        con.close()


def test_without_the_banner_r_lines_alone_do_not_place_the_s_line(tmp_path):
    """Attached mid-run with no S line read: the results before are unknown, so add one stride per round."""
    q = queue.Queue()
    dev = _Device(q)
    con = _console(tmp_path, q)
    try:
        dev.send_pcm(_pcm_for(0, 145))
        s, pad = kwsboard.stats_without_shell(con, dev, _pcm_for, sent=145, quiet_s=0.02, max_rounds=2)
        assert dev.sends == [145, STRIDE_FRAMES, STRIDE_FRAMES] and s is None
    finally:
        con.close()


def test_transport_loss_is_not_hidden(tmp_path):
    """Frames lost on the wire: no S line ever counts every frame sent. Give up after max_rounds and return the
    newest S line, which counts what arrived."""
    q = queue.Queue()
    dev = _Device(q, lose=5)
    n = 600
    dev.send_pcm(_pcm_for(0, n))
    con = _console(tmp_path, q)
    try:
        s, pad = kwsboard.stats_without_shell(con, dev, _pcm_for, sent=n, quiet_s=0.02, max_rounds=4)
        assert dev.sends[1:] == [90, 100, 100, 100] and pad == 390
        assert s is not None and s["rx"] == n + pad - 5 != n + pad
    finally:
        con.close()


class _Sender:
    """A sender for a hand-made console queue: send_pcm() calls `on_send(n)`."""

    def __init__(self, on_send):
        self.seq, self.on_send, self.sends = 0, on_send, []

    def send_pcm(self, pcm):
        n = len(pcm) // 160
        self.sends.append(n)
        self.seq += n
        self.on_send(n)
        return type("St", (), {"frames": n})()


def test_a_backlog_is_not_the_final_count(tmp_path):
    """rx counts every frame sent but frames still wait in the ring (lvl > 0): not final; continue."""
    q = queue.Queue()
    q.put(_s_line(rx=100, proc=95, lvl=5))
    con = _console(tmp_path, q)
    sender = _Sender(lambda n: q.put(_s_line(rx=100 + n, proc=100 + n, lvl=0)))
    try:
        s, padded = kwsboard.stats_without_shell(con, sender, _pcm_for, sent=100, quiet_s=0.02)
        assert sender.sends == [STRIDE_FRAMES] and padded == STRIDE_FRAMES
        assert (s["rx"], s["lvl"]) == (100 + STRIDE_FRAMES, 0)
    finally:
        con.close()


def test_waits_for_the_backlog_to_drain(tmp_path):
    """Lines that keep coming (the ring draining after a 2x burst) are read until they stop; the last S line
    counts."""
    import threading

    q = queue.Queue()
    con = _console(tmp_path, q)

    def drain():
        for k in range(5):
            time.sleep(0.03)
            lvl = 40 - 10 * k
            q.put(_s_line(rx=300, proc=300 - lvl, lvl=lvl))

    t = threading.Thread(target=drain)
    t.start()
    try:
        sender = _Sender(lambda n: pytest.fail("padded during the drain"))
        s, padded = kwsboard.stats_without_shell(con, sender, _pcm_for, sent=300, quiet_s=0.15)
        assert padded == 0 and (s["rx"], s["proc"], s["lvl"]) == (300, 300, 0)
    finally:
        t.join()
        con.close()


def test_no_s_line_at_all(tmp_path):
    con = _console(tmp_path, queue.Queue())
    sender = _Sender(lambda n: None)
    try:
        s, padded = kwsboard.stats_without_shell(con, sender, _pcm_for, sent=50, quiet_s=0.01, max_rounds=3)
        assert s is None and padded == 3 * STRIDE_FRAMES == sum(sender.sends)
    finally:
        con.close()


def test_lines_that_never_stop_time_out(tmp_path):
    class _Endless:
        def get(self, timeout):
            time.sleep(0.005)
            return _s_line(rx=1, proc=1)

        def get_nowait(self):
            raise queue.Empty

    con = kwsboard.Console(_Endless(), lambda _d: None, tmp_path / "e.log", shell=False)
    try:
        t0 = time.monotonic()
        with pytest.raises(TimeoutError):
            kwsboard.stats_without_shell(con, _Sender(lambda n: None), _pcm_for, sent=5, quiet_s=0.1, timeout_s=0.5)
        assert time.monotonic() - t0 < 2
    finally:
        con.close()


# --- the stream tests use those paths ------------------------------------------------------------------------------

def _m1_tree():
    return ast.parse((ROOT / "tests" / "board" / "test_m1_input.py").read_text())


def _calls(node, attr):
    return [c for c in ast.walk(node) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
            and c.func.attr == attr]


def test_m1_stream_tests_neither_reopen_the_tty_nor_ask_the_shell():
    """Every stream write goes through ctx.open_stream, and the final count through _final_stats (which asks the
    shell only when the image has one)."""
    funcs = {f.name: f for f in _m1_tree().body if isinstance(f, ast.FunctionDef)}
    assert not _calls(_m1_tree(), "Serial"), "a stream test opens the tty itself"
    for name, f in funcs.items():
        if name in ("test_timer_path", "_final_stats"):
            continue
        assert not _calls(f, "stats"), f"{name} asks the shell for stats"
    final = funcs["_final_stats"]
    assert _calls(final, "stats") and any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                                          and c.func.id == "stats_without_shell" for c in ast.walk(final))
    for name in ("_stream_session", "test_stream_restart_and_garbage", "test_stream_alignment",
                 "test_timestamps_after_idle"):
        assert _calls(funcs[name], "open_stream"), f"{name} does not write through ctx.open_stream"
    for name in ("_stream_session", "test_stream_restart_and_garbage", "test_stream_alignment"):
        assert any(isinstance(c.func, ast.Name) and c.func.id == "_final_stats" for c in ast.walk(funcs[name])
                   if isinstance(c, ast.Call)), f"{name} does not take its final count from _final_stats"
