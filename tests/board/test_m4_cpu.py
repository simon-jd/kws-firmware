"""M4: CPU busy time and per-stage timing on one image (Task 13)."""

from __future__ import annotations

import re

import pytest
from checks import invariants
from kwsboard import record
from kwshost.results import parse_lines
from kwshost.stages import format_breakdown, stage_breakdown

pytestmark = pytest.mark.m4

# Each field is floored to whole microseconds, and the snapshot reads the wall
# counter and the non-idle total a few instructions apart. Three summed fields,
# so t_fe + t_inf + t_rep may sit this far above t_busy.
SLACK_US = 4
WARMUP_R = 20
# Start of a report-thread record (R, S or F) anywhere on a line.
_REPORT = re.compile(r"KWS ([RSF]) ")


def _report_text(line: str) -> tuple[str, str] | None:
    """(type, text from the record's start) for an R, S or F line the report thread printed, else None.

    The shell echoes a command while results print, so a record can follow echo
    text with no separator ("kws stKWS R w=75 ..."). The shared parser does not
    take that for a record. Parse from the record's own start, so every R line
    the device printed is counted and the echo is not counted as printed bytes.
    """
    m = _REPORT.search(line)
    if m is None:
        return None
    text = line[m.start():]
    if record(text, m.group(1)) is None:
        return None
    return m.group(1), text


def _await_r(n: int):
    """Predicate: n KWS R lines have arrived since this counter started."""
    seen = 0

    def pred(line: str) -> bool:
        nonlocal seen
        if record(line, "R") is not None:
            seen += 1
        return seen >= n

    return pred


def _r_between(lines: list[str], s0_at: int, s1_at: int) -> list[dict]:
    """R records strictly between the two S lines, in console order.

    The report thread prints in posting order, so these are the windows run after
    the S0 snapshot and up to the S1 snapshot: one per window.
    """
    out = []
    for line in lines[s0_at + 1 : s1_at]:
        rep = _report_text(line)
        if rep is not None and rep[0] == "R":
            out.append(record(rep[1], "R"))
    return out


def test_cpu_stage_timing(ctx, boot):
    """N windows on the default image: busy time and the feature, invoke and report stages.

    N is 50 under QEMU and 200 on the board (the same count as test_cpu_vs_npu).
    """
    n = 50 if ctx.qemu else 200
    con = boot()
    con.banner()
    con.read_until(_await_r(WARMUP_R), timeout=60)

    s0 = con.stats()
    s0_at = len(con.lines) - 1
    assert record(con.lines[s0_at], "S") == s0, con.lines[s0_at]
    con.read_until(_await_r(n), timeout=60 + n * 0.5)
    s1 = con.stats()
    s1_at = len(con.lines) - 1
    assert record(con.lines[s1_at], "S") == s1, con.lines[s1_at]
    r_between = _r_between(con.lines, s0_at, s1_at)

    con.note(f"S0 {s0}")
    con.note(f"S1 {s1}")
    b = stage_breakdown(s0, s1, r_between)
    con.note(format_breakdown(b))

    assert b["windows"] >= n, b
    device_errors = parse_lines(con.lines).e
    assert not device_errors, device_errors
    assert not invariants(s1), invariants(s1)
    assert b["fe_us"] > 0 and b["inf_us"] > 0 and b["rep_us"] > 0, b
    assert b["fe_us"] + b["inf_us"] + b["rep_us"] <= b["busy_us"] + 3 * SLACK_US, b
    assert b["busy_us"] <= b["up_us"] + SLACK_US, b
    if b["rep_lost"] == 0:
        # Nothing was dropped from the report queue, so every window run between
        # the snapshots printed one R line, and t_inf (inject is 0 after boot)
        # is their inf_us sum within one floor per window.
        assert b["r_count"] == b["windows"], ("R lines read != windows run", b)
        assert abs(b["inf_us"] - b["inf_us_sum"]) <= b["windows"], b
    else:
        con.note(f"skip inf_us sum: the report queue dropped {b['rep_lost']} messages")

    if not ctx.qemu:
        # --baud is stored on the board target. t_rep covers S0 (printed after
        # its snapshot) and every report line before S1 (printed after its snapshot).
        baud = ctx.target.baud
        report_lines = [_report_text(con.lines[s0_at])[1]]
        for line in con.lines[s0_at + 1 : s1_at]:
            rep = _report_text(line)
            if rep is not None:
                report_lines.append(rep[1])
        nbytes = sum(len(line.rstrip("\r\n")) + 2 for line in report_lines)
        ratio = b["rep_us"] / (nbytes * 10 / baud * 1_000_000)
        con.note(f"rep/line={ratio:.3f} bytes={nbytes} baud={baud}")
        assert ratio <= 1.5, (ratio, nbytes, b["rep_us"], baud)
