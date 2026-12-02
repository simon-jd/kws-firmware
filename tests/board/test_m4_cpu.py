"""M4: CPU busy time and per-stage timing on one image (Task 13)."""

from __future__ import annotations

import pytest
from kwsboard import record
from kwshost.results import parse_lines
from kwshost.stages import format_breakdown
from stagecheck import STATS_EVERY, check_capture

pytestmark = pytest.mark.m4

WARMUP_R = 20


def _await_r(n: int):
    """Predicate: n KWS R lines have arrived since this counter started."""
    seen = 0

    def pred(line: str) -> bool:
        nonlocal seen
        if record(line, "R") is not None:
            seen += 1
        return seen >= n

    return pred


def test_cpu_stage_timing(ctx, boot):
    """N windows on the default image: busy time and the feature, invoke and report stages.

    N is 50 under QEMU and 200 on the board (the same count as test_cpu_vs_npu).

    The shell and printk share one UART. printk writes a report line byte by byte
    and the shell transmits from an interrupt, so the echo of a command typed
    while results are printing can land inside a line and make it unreadable.
    The capture sends nothing until both periodic S lines have been read.
    """
    n = 50 if ctx.qemu else 200
    con = boot()
    con.banner()
    con.read_until(_await_r(WARMUP_R), timeout=60)

    # Next S line. No command goes out during the capture: a shell echo would
    # share this UART with printk and can split a report line.
    got = con.read_until(lambda l: record(l, "S", con.note) is not None, timeout=30)
    s0 = record(got[-1], "S")
    assert s0 is not None and s0["run"] % STATS_EVERY == 0, got[-1]
    s0_at = len(con.lines) - 1
    assert record(con.lines[s0_at], "S") == s0, con.lines[s0_at]

    def _later_s(line: str) -> bool:
        rec = record(line, "S", con.note)
        return rec is not None and rec["run"] >= s0["run"] + n

    got = con.read_until(_later_s, timeout=60 + n * 0.5)
    s1 = record(got[-1], "S")
    assert s1 is not None and s1["run"] % STATS_EVERY == 0, got[-1]
    s1_at = len(con.lines) - 1
    assert record(con.lines[s1_at], "S") == s1, con.lines[s1_at]

    con.note(f"S0 {s0}")
    con.note(f"S1 {s1}")
    device_errors = parse_lines(con.lines).e
    assert not device_errors, device_errors
    b, notes = check_capture(
        con.lines, s0_at, s1_at, s0, s1, None if ctx.qemu else ctx.target.baud
    )
    con.note(format_breakdown(b))
    for note in notes:
        con.note(note)
    assert b["windows"] >= n, b
