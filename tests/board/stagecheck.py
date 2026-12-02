"""Pure checks for the CPU stage-timing capture between two KWS S lines.

No console and no board. The milestone test reads the lines; a host test can
feed a synthetic console.

The firmware reads rep_lost when it prints an S line, not when it takes the
snapshot. A report lost between a snapshot and its print is counted on the
other side of the capture. Near S0 this makes the checks stricter: the loss is
not in the capture's rep_lost, so the R count fails instead of noting it. Near
S1 a complete capture can carry rep_lost; the R count, the inf_us sum and the
consecutive-window check are then skipped, and two notes say so.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from checks import invariants
from kwsboard import record
from kwshost.stages import format_breakdown, stage_breakdown

# Periodic S lines follow a result whose win_run is a multiple of CONFIG_KWS_STATS_EVERY
# (the default is 10), same as the realtime board tests.
STATS_EVERY = 10

# Each field is floored to whole microseconds, and the snapshot reads the wall
# counter and the non-idle total a few instructions apart. Three summed fields,
# so t_fe + t_inf + t_rep may sit this far above t_busy.
SLACK_US = 4

# Start of a report-thread record (R, S, F or U) anywhere on a line.
_REPORT = re.compile(r"KWS ([RSFU]) ")


def report_text(line: str) -> tuple[str, str] | None:
    """(type, text from the record's start) for an R, S, F or U line, else None.

    The shell echoes a command while results print, so a record can follow echo
    text with no separator ("kws stKWS R w=75 ..."). The shared parser does not
    take that for a record. Parse from the record's own start, so every report
    line the device printed is counted and the echo is not counted as printed bytes.
    """
    m = _REPORT.search(line)
    if m is None:
        return None
    text = line[m.start():]
    if record(text, m.group(1)) is None:
        return None
    return m.group(1), text


def r_between(lines: list[str], s0_at: int, s1_at: int) -> list[dict]:
    """R records strictly between the two S lines, in console order.

    The report thread prints in posting order, so these are the windows run after
    the S0 snapshot and up to the S1 snapshot: one per window.
    """
    out = []
    for line in lines[s0_at + 1 : s1_at]:
        rep = report_text(line)
        if rep is not None and rep[0] == "R":
            out.append(record(rep[1], "R"))
    return out


def last_r_before(lines: list[str], at: int) -> dict | None:
    """Last parsed R record in `lines[:at]`, or None when there is none."""
    for line in reversed(lines[:at]):
        rep = report_text(line)
        if rep is not None and rep[0] == "R":
            return record(rep[1], "R")
    return None


def report_bytes(lines: list[str], s0_at: int, s1_at: int) -> int:
    """UART bytes of S0 plus every R, S, F and U line strictly between S0 and S1.

    Counted from the record's own start. The stored line has no CR LF; the UART
    sent both.
    """
    texts = [report_text(lines[s0_at])[1]]
    for line in lines[s0_at + 1 : s1_at]:
        rep = report_text(line)
        if rep is not None:
            texts.append(rep[1])
    return sum(len(text.rstrip("\r\n")) + 2 for text in texts)


def _fail(check: str, b: dict) -> None:
    raise AssertionError(f"{check}: {b}")


def check_capture(
    lines: list[str],
    s0_at: int,
    s1_at: int,
    s0: dict,
    s1: dict,
    baud: int | None = None,
    note: Callable[[str], None] | None = None,
) -> tuple[dict, list[str]]:
    """Stage breakdown of the capture, plus notes.

    Raises AssertionError naming the failing check and including the breakdown.
    `baud` is the board console baud; QEMU passes None and the UART ratio is
    not checked.

    When `note` is given it is called with the breakdown, and then with the
    UART ratio when `baud` is set, both before the checks. Each later note is
    passed to it when produced. The returned list is the skip notes and, when
    `baud` is set, the ratio note after them. The breakdown is not in that list.
    """
    rs = r_between(lines, s0_at, s1_at)
    b = stage_breakdown(s0, s1, rs)
    notes: list[str] = []
    if note is not None:
        note(format_breakdown(b))

    ratio = 0.0
    ratio_note: str | None = None
    if baud is not None:
        nbytes = report_bytes(lines, s0_at, s1_at)
        ratio = b["rep_us"] / (nbytes * 10 / baud * 1e6)
        ratio_note = f"rep/line={ratio:.3f} bytes={nbytes} baud={baud}"
        if note is not None:
            note(ratio_note)

    errs = invariants(s1, recovered=False)
    if errs:
        _fail(f"invariants: {errs}", b)
    if b["fe_us"] <= 0 or b["inf_us"] <= 0 or b["rep_us"] <= 0:
        _fail("stage time", b)
    if b["fe_us"] + b["inf_us"] + b["rep_us"] > b["busy_us"] + 3 * SLACK_US:
        _fail("fe + inf + rep above busy", b)
    if b["busy_us"] > b["up_us"] + SLACK_US:
        _fail("busy above up", b)

    for line in lines[s0_at + 1 : s1_at]:
        if "KWS R " in line and report_text(line) is None:
            _fail(f"unparsed R line: {line}", b)

    if b["r_count"] > b["windows"]:
        _fail("r_count above windows", b)

    if b["rep_lost"] == 0:
        if b["r_count"] != b["windows"]:
            _fail("R lines read != windows run", b)
        # Nothing was dropped from the report queue, so every window run between
        # the snapshots printed one R line, and t_inf (inject is 0 after boot)
        # is their inf_us sum within one floor per window.
        if abs(b["inf_us"] - b["inf_us_sum"]) > b["windows"]:
            _fail("inf_us sum", b)
    else:
        text = f"skip R count and inf_us sum: the report queue dropped {b['rep_lost']} messages"
        notes.append(text)
        if note is not None:
            note(text)

    if b["r_count"] > 0:
        if rs[-1] != last_r_before(lines, s1_at):
            _fail("anchor: last R before S1 is outside the capture", b)
        ws = [r["w"] for r in rs]
        if any(ws[i] <= ws[i - 1] for i in range(1, len(ws))):
            _fail("anchor: window numbers are not strictly increasing", b)
        prev = last_r_before(lines, s0_at)
        if prev is not None and any(w <= prev["w"] for w in ws):
            _fail("anchor: window number is not after the R line before S0", b)
        if s1["skip"] == s0["skip"] and s1["drop"] == s0["drop"] and b["rep_lost"] == 0:
            if any(ws[i] != ws[i - 1] + 1 for i in range(1, len(ws))):
                _fail("anchor: window numbers are not consecutive", b)
            if prev is not None and ws[0] != prev["w"] + 1:
                _fail("anchor: first window is not the one after S0", b)
        else:
            why = []
            if s1["skip"] != s0["skip"]:
                why.append(f"skip {s0['skip']} -> {s1['skip']}")
            if s1["drop"] != s0["drop"]:
                why.append(f"drop {s0['drop']} -> {s1['drop']}")
            if b["rep_lost"] != 0:
                why.append(f"rep_lost {b['rep_lost']}")
            text = "consecutive-window check skipped: " + "; ".join(why)
            notes.append(text)
            if note is not None:
                note(text)

    if ratio_note is not None:
        notes.append(ratio_note)
        # t_rep covers S0 (printed after its snapshot) and every report line
        # before S1 (printed after its snapshot): the R, S and F lines and the
        # U verdict line. 10 bit times per byte at `baud`. No lower bound.
        if ratio > 1.5:
            _fail(f"rep/line {ratio:.3f} above 1.5", b)
    return b, notes
