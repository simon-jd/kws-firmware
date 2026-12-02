"""check_capture on a synthetic console: one R per window, a periodic S every 10."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402
from stagecheck import STATS_EVERY, check_capture, report_bytes  # noqa: E402

BAUD = 115200
INF = 57800
WARMUP_R = 20
N = 50  # same window count as the QEMU board test

U_LINE = "KWS U st=pass checked=30 bad=0 first_bad_w=-1 got=0 want=0 act=none err=0"


def _r_text(w: int, inf: int) -> str:
    return (
        f"KWS R w={w} seq={10 * w + 99} top=2 lbl=yes score=127 "
        f"t_last={1_034_007 + 100_000 * w} t_res={1_092_426 + 100_000 * w} "
        f"inf_us={inf} gap=0 miss=0"
    )


def _s_text(run: int, t_inf: int, t_rep: int, rep_lost: int, skip: int) -> str:
    t_fe = 1_500 * run
    t_busy = t_fe + t_inf + t_rep + 300 * run
    t_up = 100_000 * run + 9_000
    return (
        f"KWS S rx={10 * run + 97} proc={10 * run + 90} drop=0 lvl=7 lost=0 hwm=7 "
        f"run={run} skip={skip} miss=0 ram_arena=23028 stack_min=1960 rx_bad=0 rx_ovr=0 "
        f"old=0 rst=0 rep_lost={rep_lost} dfirst=0 dlast=0 "
        f"t_up={t_up} t_busy={t_busy} t_fe={t_fe} t_inf={t_inf} t_rep={t_rep}"
    )


def _line_us(text: str) -> float:
    """UART time of one report line: the record text, CR LF, 10 bits per byte."""
    return (len(text.rstrip("\r\n")) + 2) * 10 / BAUD * 1e6


def console(
    *,
    factor: float = 1.05,
    windows: int = 100,
    garble_w: int | None = None,
    glue_w: int | None = None,
    drop_w: int | None = None,
    rep_lost: int = 0,
    skip_w: int | None = None,
    advance_skip: bool = False,
    u_after_w: int | None = None,
) -> list[str]:
    """Boot lines, one R per window run, and a periodic S after every 10th run.

    `t_rep` at each S is `factor` times the UART time of every report line printed
    before that snapshot. The S line itself is printed after the snapshot.
    """
    out = [
        "*** Booting Zephyr OS build probe ***",
        "KWS V fw=0.1.0 git=0123456789ab slot=0 img=confirmed clk=150000000 "
        "model=6d36665f clip=9f9772db slots=32",
    ]
    printed_us = 0.0
    t_inf = 0
    run = 0
    w = 0
    lost = 0
    skip = 0
    while run < windows:
        if skip_w is not None and w == skip_w:
            w += 1
            if advance_skip:
                skip += 1
            continue
        inf = INF + (w % 7)
        t_inf += inf
        clean = _r_text(w, inf)
        if drop_w is not None and w == drop_w:
            # The window ran; its report was not queued. Later S lines carry rep_lost.
            lost = rep_lost
        else:
            shown = clean
            if garble_w is not None and w == garble_w:
                # One echo byte inside the line, so the field no longer parses.
                shown = clean.replace(f"inf_us={inf}", f"inf_us={inf // 100}k{inf % 100:02d}")
            elif glue_w is not None and w == glue_w:
                shown = "kws st" + clean
            out.append(shown)
            # Report-thread time is the record, not a shell prefix glued in front of it.
            printed_us += _line_us(clean)
            if u_after_w is not None and w == u_after_w:
                out.append(U_LINE)
                printed_us += _line_us(U_LINE)
        run += 1
        if run % STATS_EVERY == 0:
            t_rep = int(factor * printed_us)
            out.append(_s_text(run, t_inf, t_rep, lost, skip))
            printed_us += _line_us(out[-1])
        w += 1
    return out


def pick(lines: list[str], n: int = N, warmup: int = WARMUP_R):
    """S0 and S1 the way the board test picks them: after `warmup` R lines, then run + n."""
    seen = 0
    idx = 0
    while idx < len(lines) and seen < warmup:
        if kwsboard.record(lines[idx], "R") is not None:
            seen += 1
        idx += 1
    assert seen == warmup, seen
    s0_at = None
    s0 = None
    while idx < len(lines):
        rec = kwsboard.record(lines[idx], "S")
        if rec is not None:
            s0_at = idx
            s0 = rec
            break
        idx += 1
    assert s0 is not None and s0_at is not None
    assert s0["run"] % STATS_EVERY == 0, s0
    s1 = None
    s1_at = None
    for idx in range(s0_at + 1, len(lines)):
        rec = kwsboard.record(lines[idx], "S")
        if rec is not None and rec["run"] >= s0["run"] + n:
            s1_at = idx
            s1 = rec
            break
    assert s1 is not None and s1_at is not None
    assert s1["run"] % STATS_EVERY == 0, s1
    return s0_at, s1_at, s0, s1


def test_clean_stream_without_baud_has_no_notes():
    lines = console()
    s0_at, s1_at, s0, s1 = pick(lines)
    b, notes = check_capture(lines, s0_at, s1_at, s0, s1, None)
    assert notes == []
    assert b["windows"] >= N
    assert b["r_count"] == b["windows"]
    assert b["rep_lost"] == 0


def test_clean_stream_ratio_matches_factor():
    lines = console(factor=1.05)
    s0_at, s1_at, s0, s1 = pick(lines)
    _b, notes = check_capture(lines, s0_at, s1_at, s0, s1, BAUD)
    nbytes = report_bytes(lines, s0_at, s1_at)
    assert notes == [f"rep/line=1.050 bytes={nbytes} baud={BAUD}"]


def test_ratio_above_the_limit_fails():
    lines = console(factor=1.6)
    s0_at, s1_at, s0, s1 = pick(lines)
    with pytest.raises(AssertionError, match=r"above 1\.5"):
        check_capture(lines, s0_at, s1_at, s0, s1, BAUD)


def test_dropped_r_line_with_rep_lost_skips_the_count():
    lines = console(drop_w=30, rep_lost=1)
    s0_at, s1_at, s0, s1 = pick(lines)
    b, notes = check_capture(lines, s0_at, s1_at, s0, s1, None)
    assert b["rep_lost"] == 1
    assert b["r_count"] == b["windows"] - 1
    assert "skip R count and inf_us sum: the report queue dropped 1 messages" in notes


def test_dropped_r_line_without_rep_lost_fails():
    lines = console(drop_w=30, rep_lost=0)
    s0_at, s1_at, s0, s1 = pick(lines)
    with pytest.raises(AssertionError, match="R lines read != windows run"):
        check_capture(lines, s0_at, s1_at, s0, s1, None)


def test_garbled_r_line_is_unparsed():
    lines = console(garble_w=42)
    s0_at, s1_at, s0, s1 = pick(lines)
    with pytest.raises(AssertionError, match="unparsed R line") as exc:
        check_capture(lines, s0_at, s1_at, s0, s1, None)
    assert "inf_us=578k00" in str(exc.value)


def test_echo_prefix_before_an_r_line_parses():
    lines = console(glue_w=30)
    s0_at, s1_at, s0, s1 = pick(lines)
    assert any(line.startswith("kws stKWS R ") for line in lines[s0_at + 1 : s1_at])
    b, notes = check_capture(lines, s0_at, s1_at, s0, s1, None)
    assert notes == []
    assert b["r_count"] == b["windows"]


def test_u_line_is_included_in_report_bytes():
    lines = console(u_after_w=30)
    s0_at, s1_at, s0, s1 = pick(lines)
    span = [lines[s0_at], *lines[s0_at + 1 : s1_at]]
    assert span.count(U_LINE) == 1
    others = 0
    for line in span:
        if line == U_LINE:
            continue
        if line.startswith(("KWS R ", "KWS S ", "KWS F ")):
            others += len(line.rstrip("\r\n")) + 2
    expected = others + len(U_LINE.rstrip("\r\n")) + 2
    assert report_bytes(lines, s0_at, s1_at) == expected
    _b, notes = check_capture(lines, s0_at, s1_at, s0, s1, None)
    assert notes == []


def test_skipped_window_without_the_skip_counter_fails():
    lines = console(skip_w=40, advance_skip=False)
    s0_at, s1_at, s0, s1 = pick(lines)
    with pytest.raises(AssertionError, match="consecutive"):
        check_capture(lines, s0_at, s1_at, s0, s1, None)


def test_skipped_window_with_skip_advanced_notes_it():
    lines = console(skip_w=40, advance_skip=True)
    s0_at, s1_at, s0, s1 = pick(lines)
    b, notes = check_capture(lines, s0_at, s1_at, s0, s1, None)
    assert b["r_count"] == b["windows"]
    assert any(
        n.startswith("consecutive-window check skipped") and "skip 0 -> 1" in n for n in notes
    )
