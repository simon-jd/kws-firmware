"""Stage times on the KWS S line (timer-input QEMU, kws inject 0 unless noted).

The five fields are cumulative microseconds from the last `kws reset` (or boot)
to the consumer's snapshot: t_up (wall), t_busy (non-idle CPU), t_fe (front end),
t_inf (kws_infer_run, plus the error print when it fails),
t_rep (report-thread printing).

Slack: each field is a floored microsecond count, and the snapshot reads the
wall counter and the kernel's non-idle total a few instructions apart. Allow
SLACK_US per field for that floor and that gap.
"""
from __future__ import annotations

import re
import time

from twister_harness.exceptions import TwisterHarnessTimeoutException

from kwshost.results import parse_line

# Per field, for flooring and the snapshot gap. Three summed fields, so the
# t_fe + t_inf + t_rep side may sit SLACK_US * 3 above t_busy.
SLACK_US = 4
FIELDS = ("t_up", "t_busy", "t_fe", "t_inf", "t_rep")
# Upper bounds on this image (timer input, QEMU, kws inject 0), as shares:
# - t_busy - t_fe - t_inf - t_rep against t_up. The rest is the consumer
#   outside the two stages (ring and sequence bookkeeping, run decisions, the
#   feature-dump copy, arg-max, posting results and stats, shell requests),
#   the shell, the scheduler and the interrupts that land in them: about
#   0.06 %. Front-end work (build_input, say) counted nowhere would add about
#   0.6 %.
# - t_rep against t_fe. QEMU's UART takes a byte at once, so printing costs
#   about 0.2 % of the front end; the two fields swapped would be about 500x.
REST_SHARE = 0.003
REP_FE_SHARE = 0.05
# `kws inject 50` adds at least 50 ms of sleep to inf_us. A window counts as
# injected when its inf_us is this far above the largest inject-0 inf_us.
INJECT_SEEN_US = 40_000

# Start of an R or S record anywhere on a line: the type and its first field,
# so that text such as the shell help for `kws stats` ("print a KWS S line")
# is not taken for a record.
_RS = re.compile(r"KWS R w=|KWS S rx=")


def _record(line: str) -> tuple[str, dict] | None:
    """('R' or 'S', fields) for a KWS R or S line, else None.

    The shell echoes a command a byte at a time while results print, so a
    record can follow echo text with no separator ("kws stKWS R w=75 ..."),
    which the shared parser does not take for a record. Parse from the
    record's own start instead, so that no R or S line the device printed is
    passed over. A malformed R or S line fails the test. Other KWS lines
    (V, F, E, ...) are skipped.
    """
    m = _RS.search(line)
    if m is None:
        return None
    parsed = parse_line(line[m.start():])  # a malformed record raises MalformedLine
    assert parsed is not None and parsed[0] in ("R", "S"), line
    return parsed


class _Log:
    """R and S records (parsed fields) in console order."""

    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def note(self, line: str) -> None:
        rec = _record(line)
        if rec is None:
            return
        typ, fields = rec
        if typ == "S":
            missing = [name for name in FIELDS if name not in fields]
            assert not missing, f"S line missing {missing}: {line.strip()}"
        self.events.append((typ, fields))

    def samples(self) -> list[dict]:
        return [ev for kind, ev in self.events if kind == "S"]


def _post_reset(samples: list[dict]) -> list[dict]:
    """S lines after the consumer applied `kws reset`.

    Reset sets rx back to the ring level (a few frames, against about 100 per
    second before it), so a drop in rx is the boundary. rx, not one of the
    stage fields, so that a field the reset forgets cannot move the boundary.
    If rx never falls, the first sample is already post-reset.
    """
    start = 0
    for i in range(1, len(samples)):
        if samples[i]["rx"] < samples[i - 1]["rx"]:
            start = i
    return samples[start:]


# The reset check runs the pipeline this long before `kws reset`, and the
# first S line after the reset comes CONFIG_KWS_STATS_EVERY windows (1 s)
# after it. Every field grows with run time, so each must start below its
# pre-reset value, by a wide margin.
PRE_RESET_US = 5_000_000
RESET_RATIO = 3
# Share of the `kws inject` sleep that must show up as idle time (QEMU: about 1.0).
IDLE_SHARE = 0.9


def _check_restarted(pre: dict, first: dict) -> None:
    """Each of the five fields restarted at the reset (spec: `kws reset` restarts all five)."""
    assert pre["t_up"] >= RESET_RATIO * first["t_up"], (pre, first)
    for name in FIELDS:
        assert first[name] < pre[name], (name, pre, first)


def _check_ordered(samples: list[dict]) -> None:
    assert len(samples) >= 2, samples
    for prev, cur in zip(samples, samples[1:]):
        for name in FIELDS:
            assert cur[name] >= prev[name], (name, prev, cur)
    for s in samples:
        assert s["t_fe"] + s["t_inf"] + s["t_rep"] <= s["t_busy"] + 3 * SLACK_US, s
        assert s["t_busy"] <= s["t_up"] + SLACK_US, s
        assert s["t_fe"] > 0 and s["t_rep"] > 0, s
        rest = s["t_busy"] - s["t_fe"] - s["t_inf"] - s["t_rep"]
        assert rest <= REST_SHARE * s["t_up"] + 3 * SLACK_US, (rest, s)
        assert s["t_rep"] <= REP_FE_SHARE * s["t_fe"], s


def _last_w(events, index: int) -> int:
    """Window number of the last R line before events[index]."""
    for kind, ev in reversed(events[:index]):
        if kind == "R":
            return ev["w"]
    raise AssertionError(f"no R line before event {index}")


def _windows(events, index: int, after_w: int, upto_w: int) -> list[dict]:
    """R records before events[index] with after_w < w <= upto_w, by window number."""
    by_w: dict[int, dict] = {}
    for kind, ev in events[:index]:
        if kind == "R" and after_w < ev["w"] <= upto_w:
            assert ev["w"] not in by_w, ("two R lines for one window", by_w[ev["w"]], ev)
            by_w[ev["w"]] = ev
    return [by_w[w] for w in sorted(by_w)]


def _since_reset(events, index: int, s: dict) -> list[dict]:
    """R records of the s["run"] windows run between the reset and S line events[index].

    With kws inject 0 every window runs (skip 0), so these are the run window
    numbers that end at the last R line before the S line. The report thread
    prints in posting order, so that R line is the last window the snapshot
    counts. Each of the run windows must have been read: a missing one fails
    here instead of moving the sum onto an older window.
    """
    assert s["skip"] == 0, ("a window was skipped at inject 0", s)
    last = _last_w(events, index)
    got = _windows(events, index, last - s["run"], last)
    missing = sorted(set(range(last - s["run"] + 1, last + 1)) - {r["w"] for r in got})
    assert not missing, ("no R line read for windows", missing, s)
    return got


def _index_of(events, sample: dict) -> int:
    return next(i for i, (kind, ev) in enumerate(events) if kind == "S" and ev is sample)


def _send_paced(console, log: _Log, cmd: str, gap: float = 0.01) -> None:
    """Write one byte at a time.

    The QEMU UART has a single-byte receive buffer. A whole line written while
    that byte is still unread is dropped, so pace the bytes and keep draining
    the console between them.
    """
    payload = cmd.encode() if cmd.endswith("\n") else f"{cmd}\r\n".encode()
    for byte in payload:
        console.dut.write(bytes([byte]))
        deadline = time.time() + gap
        while True:
            remain = deadline - time.time()
            if remain <= 0:
                break
            try:
                line = console.dut.readline(timeout=remain, print_output=False)
            except TwisterHarnessTimeoutException:
                break
            if not line:
                continue
            console.lines.append(line)
            log.note(line)


def _command_until(console, log: _Log, read, cmd: str, ack: str, timeout: float) -> None:
    """Send one shell command until `ack` shows up in lines read after the send.

    A retry is safe for `kws inject` (idempotent) and for `kws reset` (a second
    reset only moves the interval start, which the caller samples after this
    returns).
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        start = len(console.lines)
        _send_paced(console, log, cmd)

        def acked(_line: str = "") -> bool:
            return ack in "\n".join(console.lines[start:])

        if acked():
            return
        remain = deadline - time.time()
        if remain <= 0:
            break
        try:
            read(acked, min(4.0, remain))
            return
        except TimeoutError:
            continue
    raise AssertionError(f"no ack {ack!r} for {cmd!r}")


def test_stage_timing(console):
    log = _Log()

    def read(pred, timeout: float):
        def wrapped(line: str) -> bool:
            log.note(line)
            return pred(line)

        return console.read_until(wrapped, timeout)

    try:
        # The shell shares the one-byte UART with printk. Wait until a result
        # has been printed so the shell is past its prompt, then send one
        # command at a time.
        read(lambda line: (rec := _record(line)) is not None and rec[0] == "R", 60)
        _command_until(console, log, read, "kws inject 0", "inject 0 ms", 30)
        if not any(s["t_up"] >= PRE_RESET_US for s in log.samples()):
            read(lambda _line: any(s["t_up"] >= PRE_RESET_US for s in log.samples()), 60)
        pre_reset = log.samples()[-1]
        assert pre_reset["t_up"] >= PRE_RESET_US, pre_reset
        _command_until(console, log, read, "kws reset", "counters reset", 30)
        mark = len(log.events)

        def enough(_line: str) -> bool:
            post = _post_reset([ev for kind, ev in log.events[mark:] if kind == "S"])
            n_r = sum(1 for kind, _ev in log.events[mark:] if kind == "R")
            return n_r >= 30 and any(s["run"] >= 30 for s in post)

        read(enough, 180)
        periodic = _post_reset([ev for kind, ev in log.events[mark:] if kind == "S"])
        assert any(s["run"] >= 30 for s in periodic), periodic
        _check_ordered(periodic)
        _check_restarted(pre_reset, periodic[0])

        # t_inf matches the sum of inf_us on the R lines of windows run since
        # the reset, up to the R line that precedes this S line. inject is 0,
        # so inf_us is the kws_infer_run time, as t_inf is. Flooring each
        # window against flooring the total is within 1 us per window.
        periodic_ids = {id(s) for s in periodic}
        for index, (kind, s) in enumerate(log.events):
            if kind != "S" or id(s) not in periodic_ids:
                continue
            lines = _since_reset(log.events, index, s)
            inf_sum = sum(r["inf_us"] for r in lines)
            assert abs(s["t_inf"] - inf_sum) <= s["run"], (s["t_inf"], inf_sum, s)

        n_at_stats = len(log.events)
        # `kws stats` has no text of its own: the reply is the next S line.
        # The shell echoes the command one byte at a time between R lines, so
        # the echo is not a contiguous ack. A periodic S line is the same
        # kind of snapshot.
        _send_paced(console, log, "kws stats")
        if not any(kind == "S" for kind, _ev in log.events[n_at_stats:]):
            read(lambda line: any(kind == "S" for kind, _ev in log.events[n_at_stats:]), 30)
        with_reply = _post_reset([ev for kind, ev in log.events[mark:] if kind == "S"])
        assert len(with_reply) >= len(periodic) + 1, with_reply
        _check_ordered(with_reply)
        reply = with_reply[-1]
        reply_at = _index_of(log.events, reply)
        reply_lines = _since_reset(log.events, reply_at, reply)
        reply_inf = sum(r["inf_us"] for r in reply_lines)
        assert abs(reply["t_inf"] - reply_inf) <= reply["run"], (reply["t_inf"], reply_inf, reply)

        # About 3 s of kws inject 50. The sleep is idle time, and inf_us
        # includes it while t_inf does not.
        before = with_reply[-1]
        before_at = _index_of(log.events, before)
        _command_until(console, log, read, "kws inject 50", "inject 50 ms", 30)
        _drain(console, log, 3.0)
        n_at_after = len(log.events)
        _send_paced(console, log, "kws stats")
        if not any(kind == "S" for kind, _ev in log.events[n_at_after:]):
            read(lambda line: any(kind == "S" for kind, _ev in log.events[n_at_after:]), 30)
        after = log.samples()[-1]
        after_at = _index_of(log.events, after)
        # The windows run between the two snapshots, by window number: the
        # ones after the last R line before `before`, up to the last R line
        # before `after`. inject 50 may skip windows, so their numbers need
        # not be consecutive, but there is one R line per run.
        between = _windows(
            log.events, after_at, _last_w(log.events, before_at), _last_w(log.events, after_at)
        )
        assert between, "inject 50 produced no result"
        assert len(between) == after["run"] - before["run"], (len(between), before, after)
        inject0_max = max(r["inf_us"] for r in reply_lines)
        assert any(r["inf_us"] >= inject0_max + INJECT_SEEN_US for r in between), (
            inject0_max,
            between[-3:],
        )
        inf_sum = sum(r["inf_us"] for r in between)
        dt_busy = after["t_busy"] - before["t_busy"]
        dt_up = after["t_up"] - before["t_up"]
        dt_inf = after["t_inf"] - before["t_inf"]
        # Flooring can move a difference by about 1 us per window. The 50 ms
        # sleep is in inf_us and not in t_inf, so the gap is larger than that.
        assert dt_inf + len(between) < inf_sum, (dt_inf, inf_sum, len(between))
        # inf_sum - dt_inf is the time these windows slept in `kws inject`. The
        # consumer is blocked then, and apart from short report-thread and shell
        # work the CPU idles, so at least IDLE_SHARE of it must be missing from
        # t_busy. (A t_busy that counted idle time would grow like t_up.)
        sleep_us = inf_sum - dt_inf
        idle_us = dt_up - dt_busy
        assert idle_us >= IDLE_SHARE * sleep_us, (idle_us, sleep_us, before, after)
    finally:
        try:
            _send_paced(console, log, "kws inject 0")
            console.read_until(lambda line: "inject 0 ms" in line, 15)
        except Exception:
            pass


def _drain(console, log: _Log, seconds: float) -> None:
    """Read console lines for about `seconds` of wall time."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        remain = deadline - time.time()
        if remain <= 0:
            break
        try:
            line = console.dut.readline(timeout=min(0.5, remain), print_output=False)
        except TwisterHarnessTimeoutException:
            continue
        if not line:
            continue
        console.lines.append(line)
        log.note(line)
