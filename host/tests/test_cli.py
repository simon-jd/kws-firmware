import argparse
import array
import sys
import wave
from pathlib import Path

import pytest
import serial

from kwshost import cli, frame


class RateClock:
    """monotonic() is bytes written divided by `rate`, so the measured throughput is that rate."""

    def __init__(self, rate: float):
        self.rate = rate
        self.nbytes = 0

    def monotonic(self) -> float:
        return self.nbytes / self.rate

    def on_write(self, n: int) -> None:
        self.nbytes += n


class FakePort:
    def __init__(self, clock: RateClock):
        self.clock = clock

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def write(self, data) -> int:
        self.clock.on_write(len(data))
        return len(data)

    def flush(self) -> None:
        return None


@pytest.mark.parametrize("rate, code", [(40_000, 1), (64_000, 0), (70_000, 0)])
def test_throughput_threshold(monkeypatch, capsys, rate, code):
    clock = RateClock(rate)
    # _open_port(port, baud); this stand-in only drives the clock.
    monkeypatch.setattr(cli, "_open_port", lambda _port, _baud=None: FakePort(clock))
    monkeypatch.setattr(cli.time, "monotonic", clock.monotonic)
    rc = cli.main(["throughput", "--port", "fake", "--seconds", "0.25"])
    out = capsys.readouterr().out.strip()
    assert rc == code, out
    assert out.startswith("throughput frames=")
    assert f"bytes_per_s={rate:.0f}" in out
    assert "need=64000" in out


def _subparser(parser: argparse.ArgumentParser, cmd: str):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            found = action.choices.get(cmd)
            assert found is not None, f"unknown command {cmd}"
            return found
    raise AssertionError("parser has no subcommands")


def _option(parser, flag: str):
    for action in parser._actions:
        if flag in getattr(action, "option_strings", ()):
            return action
    return None


def _placeholder(action) -> str:
    if action.choices:
        return str(next(iter(action.choices)))
    if action.type is int:
        return "0"
    if action.type is float:
        return "1.0"
    return "x"


def _usage_argv(parser: argparse.ArgumentParser, line: str) -> list[str]:
    """argv for one docstring line. Brackets mark optional options; they are included."""
    body = line.split("python -m kwshost", 1)[1].split("(", 1)[0]
    tokens = body.replace("[", " ").replace("]", " ").split()
    cmd, *rest = tokens
    sub = _subparser(parser, cmd)
    argv = [cmd]
    i = 0
    while i < len(rest):
        tok = rest[i]
        assert tok.startswith("--"), f"expected an option in {line!r}, got {tok!r}"
        action = _option(sub, tok)
        assert action is not None, f"{tok} in {line!r} is not accepted"
        argv.append(tok)
        i += 1
        if action.nargs != 0:
            argv.append(_placeholder(action))
            if i < len(rest) and not rest[i].startswith("--"):
                i += 1
    return argv


def test_docstring_usage_parses():
    parser = cli.build_parser()
    lines = [ln.strip() for ln in cli.__doc__.splitlines() if "python -m kwshost " in ln]
    cmds = []
    for line in lines:
        argv = _usage_argv(parser, line)
        cmds.append(argv[0])
        try:
            parser.parse_args(argv)
        except SystemExit as exc:
            raise AssertionError(f"rejected {line!r} as {argv}") from exc
    # wav send, clip send, then throughput, check, report, gen-vectors
    assert cmds == ["send", "send", "throughput", "check", "report", "gen-vectors"]


class RecordingSerial:
    """serial.Serial stand-in. Records the baudrate and every byte written; opens nothing."""

    def __init__(self, port, baudrate=None, timeout=None, write_timeout=None, **_kwargs):
        self.port = port
        self.baudrate = baudrate
        self.written = bytearray()
        self._clock = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def write(self, data) -> int:
        self.written.extend(data)
        if self._clock is not None:
            self._clock.on_write(len(data))
        return len(data)

    def flush(self) -> None:
        return None


def _patch_serial(monkeypatch, clock=None):
    opened = []

    class _Serial(RecordingSerial):
        def __init__(self, port, baudrate=None, timeout=None, write_timeout=None, **kwargs):
            super().__init__(port, baudrate, timeout, write_timeout, **kwargs)
            self._clock = clock
            opened.append(self)

    monkeypatch.setattr(serial, "Serial", _Serial)
    return opened


def _instant_sender(monkeypatch):
    """Skip FrameSender's 10 ms sleep. The bytes do not depend on it; a full clip would otherwise take 12 s."""
    import kwshost.sender as sender

    orig = sender.FrameSender.__init__

    def init(self, port, period_s=0.010, clock=None, sleep=None, seq0=0):
        if clock is None:
            clock = sender.time.monotonic
        if sleep is None:
            sleep = lambda _dt: None
        orig(self, port, period_s, clock, sleep, seq0)

    monkeypatch.setattr(sender.FrameSender, "__init__", init)


def _le_samples(samples: list[int]) -> bytes:
    raw = array.array("h", samples)
    if sys.byteorder != "little":
        raw.byteswap()
    return raw.tobytes()


def _write_wav(path, samples: list[int]) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(_le_samples(samples))


def _frames_of(data: bytes):
    dec = frame.StreamDecoder()
    frames = dec.feed(data)
    assert dec.stats["bad"] == 0 and not dec.buf
    return frames


def _expect_pcm(samples: list[int]):
    n = (len(samples) + frame.SAMPLES - 1) // frame.SAMPLES
    padded = list(samples) + [0] * (n * frame.SAMPLES - len(samples))
    return n, padded


def test_send_clip_baud_and_frames(tmp_path, monkeypatch):
    """3.5 frames of a ramp: the port opens at --baud, the tail is zero-padded, seq runs 0..n-1."""
    samples = [i * 17 - 400 for i in range(frame.SAMPLES * 3 + frame.SAMPLES // 2)]
    path = tmp_path / "ramp.bin"
    path.write_bytes(_le_samples(samples))
    opened = _patch_serial(monkeypatch)
    _instant_sender(monkeypatch)
    rc = cli.main(["send", "--port", "fake", "--baud", "921600", "--clip", str(path)])
    assert rc == 0
    assert len(opened) == 1 and opened[0].port == "fake" and opened[0].baudrate == 921600
    frames = _frames_of(bytes(opened[0].written))
    n, padded = _expect_pcm(samples)
    assert [f.seq for f in frames] == list(range(n))
    assert [sample for f in frames for sample in f.pcm] == padded


def test_send_accepts_shipped_clip(monkeypatch):
    clip = Path(__file__).resolve().parents[2] / "app" / "audio" / "clip.bin"
    raw = clip.read_bytes()
    assert len(raw) % 2 == 0
    n = (len(raw) // 2 + frame.SAMPLES - 1) // frame.SAMPLES
    opened = _patch_serial(monkeypatch)
    _instant_sender(monkeypatch)
    rc = cli.main(["send", "--port", "fake", "--clip", str(clip)])
    assert rc == 0
    frames = _frames_of(bytes(opened[0].written))
    assert len(frames) == n
    assert [f.seq for f in frames] == list(range(n))


def test_send_wav_defaults_to_1m_baud(tmp_path, monkeypatch):
    samples = [1000, -1000, 50, -50] * (frame.SAMPLES // 4)
    path = tmp_path / "clip.wav"
    _write_wav(path, samples)
    opened = _patch_serial(monkeypatch)
    _instant_sender(monkeypatch)
    rc = cli.main(["send", "--port", "fake", "--wav", str(path)])
    assert rc == 0
    assert opened[0].baudrate == 1_000_000
    frames = _frames_of(bytes(opened[0].written))
    n, padded = _expect_pcm(samples)
    assert [f.seq for f in frames] == list(range(n))
    assert [sample for f in frames for sample in f.pcm] == padded


@pytest.mark.parametrize(
    "argv",
    [
        ["send", "--port", "fake", "--wav", "a.wav", "--clip", "a.bin"],
        ["send", "--port", "fake"],
    ],
)
def test_send_requires_exactly_one_of_wav_or_clip(argv):
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2


def test_send_clip_odd_byte_count_exits_2(tmp_path, capsys):
    path = tmp_path / "clip.bin"
    path.write_bytes(b"\x00\x01\x02")
    with pytest.raises(SystemExit) as exc:
        cli.main(["send", "--port", "fake", "--clip", str(path)])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert str(path) in err
    assert "odd byte count" in err


@pytest.mark.parametrize("extra, baud", [(["--baud", "921600"], 921600), ([], 1_000_000)])
def test_throughput_opens_at_baud(monkeypatch, extra, baud):
    clock = RateClock(64_000)
    opened = _patch_serial(monkeypatch, clock)
    monkeypatch.setattr(cli.time, "monotonic", clock.monotonic)
    rc = cli.main(["throughput", "--port", "fake", "--seconds", "0.05", *extra])
    assert rc == 0
    assert len(opened) == 1 and opened[0].port == "fake" and opened[0].baudrate == baud


# Last S line carries every field report.c prints, plus one appended after them.
_FULL_S = [
    ("rx", 200), ("proc", 190), ("drop", 6), ("lvl", 4), ("lost", 6), ("hwm", 8),
    ("run", 20), ("skip", 1), ("miss", 0), ("ram_arena", 24000), ("stack_min", 400),
    ("rx_bad", 2), ("rx_ovr", 1), ("old", 5), ("rst", 1), ("rep_lost", 3), ("extra", 9),
]
# An older S line: the fields up through stack_min, and nothing after.
_OLD_S = [
    ("rx", 120), ("proc", 118), ("drop", 0), ("lvl", 2), ("lost", 0), ("hwm", 4),
    ("run", 3), ("skip", 0), ("miss", 1), ("ram_arena", 24000), ("stack_min", 512),
]
_E_TEXTS = [
    "infer failed seq=5",
    "AllocateTensors failed (arena 65536 B)",
]


def _s_line(pairs) -> str:
    return "KWS S " + " ".join(f"{k}={v}" for k, v in pairs)


def _banner_and_result() -> str:
    return (
        "KWS V fw=0.1.0 git=be2cb6732e04 slot=0 img=confirmed clk=150000000 model=1a2b3c4d\n"
        "KWS R w=0 seq=99 top=2 lbl=yes score=97 t_last=990000 t_res=1003000 inf_us=9000 gap=0 miss=0\n"
    )


def _full_log() -> str:
    return (
        _banner_and_result()
        + _s_line(_OLD_S) + "\n"
        + _s_line(_FULL_S) + "\n"
        + "".join(f"KWS E {text}\n" for text in _E_TEXTS)
    )


def _run(tmp_path, argv, text: str, capsys):
    path = tmp_path / "run.log"
    path.write_text(text)
    rc = cli.main([*argv, "--log", str(path)])
    return rc, capsys.readouterr().out


def _cells(row: str) -> list[str]:
    return [c.strip() for c in row.strip().strip("|").split("|")]


def _s_table(out: str):
    lines = out.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("| rx |"):
            return _cells(line), _cells(lines[i + 2])
    raise AssertionError(f"no S table:\n{out}")


def test_report_s_table_uses_the_last_line_fields(tmp_path, capsys):
    _rc, out = _run(tmp_path, ["report"], _full_log(), capsys)
    header, data = _s_table(out)
    assert header == [k for k, _v in _FULL_S], out
    assert data == [str(v) for _k, v in _FULL_S]


def test_report_prints_device_errors_in_a_fenced_block(tmp_path, capsys):
    _rc, out = _run(tmp_path, ["report"], _full_log(), capsys)
    lines = out.splitlines()
    i = lines.index("device errors: 2")
    assert lines[i + 1:i + 2 + len(_E_TEXTS) + 1] == ["```", *_E_TEXTS, "```"]


def test_report_older_s_line_prints_its_own_fields_and_no_errors(tmp_path, capsys):
    _rc, out = _run(tmp_path, ["report"], _banner_and_result() + _s_line(_OLD_S) + "\n", capsys)
    header, data = _s_table(out)
    assert header == [k for k, _v in _OLD_S]
    assert data == [str(v) for _k, v in _OLD_S]
    assert "rx_bad" not in out
    assert "error" not in out.lower()


# One window, and rx == proc + drop + lvl with the ring drained, so the check passes apart from E lines.
_CHECK_OK = (
    "KWS R w=0 seq=90 top=2 lbl=yes score=97 t_last=900000 t_res=909000 inf_us=8000 gap=0 miss=0\n"
    "KWS S rx=100 proc=100 drop=0 lvl=0 lost=0 hwm=2 run=10 skip=0 miss=0\n"
)


def test_check_fails_on_a_device_error(tmp_path, capsys):
    rc, out = _run(tmp_path, ["check"], _CHECK_OK + "KWS E infer failed seq=5\n", capsys)
    assert rc == 1 and "DEVICE ERROR: infer failed seq=5" in out and "CHECK FAILED" in out, out
    assert "windows=1 skipped=0 gap_windows=0 misaligned=0" in out
    assert "last S: rx=100 proc=100 drop=0 lvl=0 lost=0" in out
    assert "malformed=0" in out


def test_check_ok_without_a_device_error(tmp_path, capsys):
    rc, out = _run(tmp_path, ["check"], _v_line("a1b2c3d4") + _CHECK_OK, capsys)
    assert rc == 0 and out.strip().endswith("CHECK OK"), out
    assert "DEVICE ERROR" not in out
    assert "malformed=0" in out


def _v_line(clip: str) -> str:
    return (
        "KWS V fw=0.1.0 git=abc123 slot=0 img=confirmed clk=150000000 "
        f"model=1a2b3c4d clip={clip} slots=32\n"
    )


# Same trailing drop as test_check_accounting_stream_allows_trailing_drop.
_TRAILING_DROP = "KWS S rx=1000 proc=673 drop=327 lvl=0 lost=326 hwm=32 run=60 skip=0 miss=0\n"


def test_check_clip_none_uses_stream_path(tmp_path, capsys):
    rc, out = _run(tmp_path, ["check"], _v_line("none") + _TRAILING_DROP, capsys)
    assert rc == 0 and "CHECK OK" in out, out
    assert "path=stream" in out, out
    assert "ACCOUNTING ERROR" not in out


def test_check_path_timer_rejects_trailing_drop(tmp_path, capsys):
    rc, out = _run(tmp_path, ["check", "--path", "timer"], _v_line("none") + _TRAILING_DROP, capsys)
    assert rc == 1 and "CHECK FAILED" in out, out
    assert "path=timer" in out and "(no V line)" not in out, out


def test_check_clip_crc_uses_timer_path(tmp_path, capsys):
    rc, out = _run(tmp_path, ["check"], _v_line("a1b2c3d4") + _TRAILING_DROP, capsys)
    assert rc == 1 and "CHECK FAILED" in out, out
    assert "path=timer" in out and "path=stream" not in out, out


# A stream log captured from the console mid-run (no V line), with three frames lost in transport.
_STREAM_TRANSPORT_LOSS = (
    "KWS S rx=997 proc=997 drop=0 lvl=0 lost=3 hwm=2 run=99 skip=0 miss=0 rx_bad=3\n"
)


def test_check_without_v_line_applies_only_the_rules_of_both_paths(tmp_path, capsys):
    # The path is unknown: neither the timer bounds (lost <= drop, lost >= drop) nor the
    # stream bound without --sent. A stream log with transport loss and one with a trailing
    # drop both raise no error; the output says which rules were left out, and the verdict
    # is incomplete, not a pass.
    for text in (_TRAILING_DROP, _STREAM_TRANSPORT_LOSS):
        rc, out = _run(tmp_path, ["check"], text, capsys)
        assert rc == 3 and "CHECK INCOMPLETE" in out and "CHECK OK" not in out, out
        assert "ACCOUNTING ERROR" not in out, out
        assert "path=unknown (no V line" in out and "--path timer|stream" in out, out
    # Explicit --path still applies that path's rules to a log with no V line.
    rc, out = _run(tmp_path, ["check", "--path", "timer"], _TRAILING_DROP, capsys)
    assert rc == 1 and "CHECK FAILED" in out and "path=timer" in out, out
    rc, out = _run(tmp_path, ["check", "--path", "stream"], _STREAM_TRANSPORT_LOSS, capsys)
    assert rc == 0 and "path=stream" in out, out


def test_check_without_v_line_keeps_the_rules_of_both_paths(tmp_path, capsys):
    broken = "KWS S rx=412 proc=400 drop=0 lvl=0 lost=0 hwm=1 run=1 skip=0 miss=0\n"
    rc, out = _run(tmp_path, ["check"], broken, capsys)
    assert rc == 1 and "ACCOUNTING ERROR: S line 0 (rx=412): rx 412 != proc 400" in out, out
    # With --sent the transport bound holds on either path: 3 lost > 0 dropped + 1 not received.
    rc, out = _run(tmp_path, ["check", "--sent", "998"], _STREAM_TRANSPORT_LOSS, capsys)
    assert rc == 1 and "lost 3 > drop 0 + transport 1" in out, out
    rc, out = _run(tmp_path, ["check", "--sent", "1000"], _STREAM_TRANSPORT_LOSS, capsys)
    assert rc == 3 and "ACCOUNTING ERROR" not in out, out


def test_check_v_line_without_clip_field_is_an_unknown_path(tmp_path, capsys):
    # Stream builds existed before the V line gained clip=, so an older V line says nothing about the path.
    old_v = "KWS V fw=0.1.0 git=abc123 slot=0 img=confirmed clk=150000000 model=1a2b3c4d\n"
    rc, out = _run(tmp_path, ["check"], old_v + _STREAM_TRANSPORT_LOSS, capsys)
    assert rc == 3 and "path=unknown (V line has no clip=" in out, out


# The two timer-path logs of refactor-review F11 (third reproduction): 50 frames missing from the
# sequence with no ring drop, i.e. holes that are not ring drops. The first has a V line from
# before clip= existed, the second (a capture started mid-run) has no V line.
_F11_HOLES_OLD_V = (
    "KWS V fw=0.1.0 git=abc slot=0 img=test clk=150000000 model=6d36665f\n"
    "KWS R w=0 seq=99 top=0 lbl=_silence_ score=127 t_last=1 t_res=2 inf_us=1 gap=0 miss=0\n"
    "KWS R w=1 seq=109 top=0 lbl=_silence_ score=127 t_last=1 t_res=2 inf_us=1 gap=1 miss=0\n"
    "KWS S rx=1000 proc=1000 drop=0 lvl=0 lost=50 hwm=3 run=90 skip=0 miss=0 ram_arena=1 stack_min=1 "
    "rx_bad=0 rx_ovr=0 old=0 rst=0 rep_lost=0\n"
)
_F11_HOLES_NO_V = "KWS S rx=1000 proc=1000 drop=0 lvl=0 lost=50 hwm=3 run=99 skip=0 miss=0\n"


def test_check_unknown_path_is_not_reported_as_a_full_pass(tmp_path, capsys):
    # Without the path the timer rules cannot run, so lost 50 > drop 0 goes unchecked. The verdict
    # and the exit code must say so, not read like a full pass.
    for text, why in ((_F11_HOLES_OLD_V, "V line has no clip="), (_F11_HOLES_NO_V, "no V line")):
        rc, out = _run(tmp_path, ["check"], text, capsys)
        assert rc == 3, out
        assert "CHECK OK" not in out and "ACCOUNTING ERROR" not in out, out
        assert out.strip().splitlines()[-1] == (
            "CHECK INCOMPLETE: input path unknown, timer and stream rules not checked "
            "(pass --path timer|stream)"
        ), out
        assert f"path=unknown ({why}" in out, out
        # With the path given, the timer rules apply and the holes fail the check.
        rc, out = _run(tmp_path, ["check", "--path", "timer"], text, capsys)
        assert rc == 1 and out.strip().endswith("CHECK FAILED"), out
        assert "ACCOUNTING ERROR: S line 0 (rx=1000): lost 50 > drop 0" in out, out


def test_check_unknown_path_with_an_error_still_fails(tmp_path, capsys):
    # A failure that the rules of both paths (or a KWS E line) find is a failure, not incomplete.
    broken = "KWS S rx=412 proc=400 drop=0 lvl=0 lost=0 hwm=1 run=1 skip=0 miss=0\n"
    for text in (broken, _F11_HOLES_NO_V + "KWS E infer failed seq=5\n"):
        rc, out = _run(tmp_path, ["check"], text, capsys)
        assert rc == 1 and out.strip().endswith("CHECK FAILED"), out
        assert "CHECK INCOMPLETE" not in out, out


def test_check_auto_follows_the_last_v_line(tmp_path, capsys):
    # A log can hold more than one boot; the image that printed the S lines is the last one.
    rc, out = _run(tmp_path, ["check"], _v_line("a1b2c3d4") + _v_line("none") + _TRAILING_DROP, capsys)
    assert rc == 0 and "path=stream" in out, out
    rc, out = _run(tmp_path, ["check"], _v_line("none") + _v_line("a1b2c3d4") + _TRAILING_DROP, capsys)
    assert rc == 1 and "path=timer" in out and "path=stream" not in out, out


def test_check_fails_on_a_broken_mid_run_s_line(tmp_path, capsys):
    # The last line is consistent. The line before it is not, and that is the one to name.
    text = (
        _v_line("none")
        + "KWS S rx=412 proc=400 drop=0 lvl=0 lost=0 hwm=1 run=1 skip=0 miss=0\n"
        + "KWS S rx=500 proc=500 drop=0 lvl=0 lost=0 hwm=1 run=1 skip=0 miss=0\n"
    )
    rc, out = _run(tmp_path, ["check"], text, capsys)
    assert rc == 1 and "CHECK FAILED" in out, out
    assert "ACCOUNTING ERROR: S line 0 (rx=412):" in out, out
    assert "last S: rx=500 proc=500 drop=0 lvl=0 lost=0 path=stream" in out, out


def test_check_timer_rejects_holes_that_are_not_ring_drops(tmp_path, capsys):
    text = (
        _v_line("a1b2c3d4")
        + "KWS S rx=6000 proc=6000 drop=0 lvl=0 lost=50 hwm=1 run=1 skip=0 miss=0\n"
    )
    rc, out = _run(tmp_path, ["check"], text, capsys)
    assert rc == 1 and "CHECK FAILED" in out, out
    assert "path=timer" in out and "path=stream" not in out, out
    assert "ACCOUNTING ERROR:" in out and "lost 50 > drop 0" in out, out


def test_check_reads_s_lines_of_older_images_without_lvl(tmp_path, capsys):
    # Images from before the S line had lvl= (the ring level, taken as 0 here).
    old = (
        _v_line("a1b2c3d4")
        + "KWS S rx=100 proc=100 drop=0 lost=0 hwm=2 run=10 skip=0 miss=0\n"
    )
    rc, out = _run(tmp_path, ["check"], old, capsys)
    assert rc == 0 and "CHECK OK" in out, out
    assert "lvl=None" in out, out
    rc, out = _run(tmp_path, ["check"], old.replace("proc=100", "proc=99"), capsys)
    assert rc == 1 and "rx 100 != proc 99 + drop 0 + lvl 0" in out, out
