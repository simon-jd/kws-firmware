"""Console logs carry a UTC arrival time. Parsers still see the device line.

A reader thread queues `(host time, line)`. Host tests queue a bare string, and that
string is stamped when it is read. `kwshost check` and `kwshost report` treat a prefixed
log the same as the same log without prefixes. An old log, with no prefix, still parses.
"""

import queue
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402
from kwshost.cli import main  # noqa: E402
from kwshost.results import parse_lines  # noqa: E402

_V = "KWS V fw=0.1.0 git=be2cb6732e04 slot=0 img=confirmed clk=150000000 model=1a2b3c4d clip=a1b2c3d4 slots=32"
_R = "KWS R w=0 seq=90 top=2 lbl=yes score=97 t_last=900000 t_res=909000 inf_us=8000 gap=0 miss=0"
_S = "KWS S rx=100 proc=100 drop=0 lvl=0 lost=0 hwm=2 run=10 skip=0 miss=0"
_BOOT = "*** Booting Zephyr OS build 41d10b597304 ***"
_LINES = [_BOOT, _V, _R, _S]


def _records(text: str):
    log = parse_lines(text.splitlines())
    return (log.v, log.r, log.s, log.u, log.e, log.f, log.malformed, log.other)


def _run(tmp_path, name, argv, text, capsys):
    path = tmp_path / name
    path.write_text(text)
    rc = main([*argv, "--log", str(path)])
    return rc, capsys.readouterr().out


def test_console_writes_the_arrival_prefix_and_keeps_the_device_line(tmp_path):
    """A queued pair keeps its host time. A bare string is stamped when it is read."""
    when = datetime(2020, 1, 2, 3, 4, 5, 123000, tzinfo=timezone.utc).timestamp()
    back = datetime.fromtimestamp(when, timezone.utc)
    assert (back.hour, back.minute, back.second, back.microsecond // 1000) == (3, 4, 5, 123)

    q: queue.Queue = queue.Queue()
    q.put((when, _V))
    q.put("plain line")
    q.put((when, "STALE"))
    q.put("ALSO STALE")
    con = kwsboard.Console(q, lambda _data: None, tmp_path / "console.log")
    try:
        assert con.readline(1) == _V
        time.sleep(0.05)
        before = time.time()
        assert con.readline(1) == "plain line"
        after = time.time()
        con.drain_as_notes("during flash")
        con.note("hello")
    finally:
        con.close()

    assert con.lines == [_V, "plain line"]
    assert con.times[0] == when
    assert before <= con.times[1] <= after
    logged = (tmp_path / "console.log").read_text().splitlines()
    assert logged[0] == f"03:04:05.123 {_V}"
    assert logged[1] == f"{kwsboard.format_host_time(con.times[1])} plain line"
    assert not logged[1].startswith("03:04:05.123")
    note = re.compile(r"^# \d{2}:\d{2}:\d{2}\.\d{3} ")
    for stale in ("STALE", "ALSO STALE"):
        notes = [line for line in logged if line.endswith(f"during flash: {stale}")]
        assert len(notes) == 1, logged
        assert note.match(notes[0]), notes
        assert "(" not in notes[0]
    assert note.match(logged[-1]) and logged[-1].endswith(" hello")


def test_prefixed_log_checks_and_reports_like_an_old_log(tmp_path, capsys):
    """`kwshost check` and `kwshost report` ignore the arrival prefix. An old log still parses."""
    old_lines = ["# 12:00:01 harness ready", *_LINES]
    new_lines = ["# 12:00:01.001 harness ready"] + [f"12:00:00.{i:03d} {line}" for i, line in enumerate(_LINES)]
    old, new = "\n".join(old_lines) + "\n", "\n".join(new_lines) + "\n"
    assert _records(old) == _records(new)
    assert _records(old)[0][0]["fw"] == "0.1.0" and _records(old)[6] == 0

    rc_old, out_old = _run(tmp_path, "old.log", ["check"], old, capsys)
    rc_new, out_new = _run(tmp_path, "new.log", ["check"], new, capsys)
    assert rc_old == rc_new == 0
    assert out_old == out_new
    assert "CHECK OK" in out_old and "malformed=0" in out_old

    rc_old, out_old = _run(tmp_path, "old.log", ["report", "--title", "Run"], old, capsys)
    rc_new, out_new = _run(tmp_path, "new.log", ["report", "--title", "Run"], new, capsys)
    assert rc_old == rc_new == 0
    assert out_old == out_new
    assert "rx" in out_old and "0.1.0" in out_old


def test_console_records_the_host_time_of_each_command(tmp_path):
    sent: list[bytes] = []
    con = kwsboard.Console(queue.Queue(), sent.append, tmp_path / "console.log")
    try:
        before = time.time()
        con.command("kws version")
        con.command("kws selftest")
        after = time.time()
    finally:
        con.close()
    assert [c for _t, c in con.requests] == ["kws version", "kws selftest"]
    assert all(before <= t <= after for t, _c in con.requests)
    assert con.requests[0][0] <= con.requests[1][0]
    assert sent == [b"kws version\r", b"kws selftest\r"]


def test_host_time_milliseconds_are_truncated():
    when = datetime(2020, 1, 2, 3, 4, 5, 999_600, tzinfo=timezone.utc).timestamp()
    assert kwsboard.format_host_time(when) == "03:04:05.999"
