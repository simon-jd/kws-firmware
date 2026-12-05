"""check_capture and test_cpu_stage_timing on a synthetic console.

One R per window and a periodic S every 10 runs. The console tests run
test_cpu_stage_timing itself on a queue that already holds every line, so each
read returns at once: no board and no QEMU.
"""

from __future__ import annotations

import queue
import re
import sys
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402
from stagecapture import WARMUP_R  # noqa: E402
from stagecheck import SLACK_US, STATS_EVERY, check_capture, report_bytes  # noqa: E402

# The m4 mark is registered by the board conftest, which this host run does not load.
with warnings.catch_warnings():
    warnings.simplefilter("ignore", pytest.PytestUnknownMarkWarning)
    import test_m4_cpu  # noqa: E402
    import test_m4_npu  # noqa: E402

BAUD = 115200
INF = 57800
N = 50  # same window count as the QEMU board test

U_LINE = "KWS U st=pass checked=30 bad=0 first_bad_w=-1 got=0 want=0 act=none err=0"


def _r_text(w: int, inf: int) -> str:
    return (
        f"KWS R w={w} seq={10 * w + 99} top=2 lbl=yes score=127 "
        f"t_last={1_034_007 + 100_000 * w} t_res={1_092_426 + 100_000 * w} "
        f"inf_us={inf} gap=0 miss=0"
    )


def _s_text(
    run: int,
    t_inf: int,
    t_rep: int,
    rep_lost: int,
    skip: int,
    drop: int = 0,
    lost: int = 0,
    rx_extra: int = 0,
) -> str:
    t_fe = 1_500 * run
    t_busy = t_fe + t_inf + t_rep + 300 * run
    t_up = 100_000 * run + 9_000
    return (
        f"KWS S rx={10 * run + 97 + rx_extra} proc={10 * run + 90} drop={drop} lvl=7 lost={lost} hwm=7 "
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
    u_lines: tuple[str, ...] = (U_LINE,),
    img: str = "confirmed",
    swap_w: int | None = None,
    ring_drop_w: int | None = None,
) -> list[str]:
    """Boot lines, one R per window run, and a periodic S after every 10th run.

    `t_rep` at each S is `factor` times the UART time of every report line printed
    before that snapshot. The S line itself is printed after the snapshot.

    `garble_w` and `glue_w` may name the same window: the echo prefix is added
    after the field is garbled. `swap_w` exchanges that window's R line with the
    next one. `ring_drop_w` omits one window number (the window still runs) and
    from there the S lines count one more drop, one more lost frame and one
    more received frame.
    """
    out = [
        "*** Booting Zephyr OS build probe ***",
        f"KWS V fw=0.1.0 git=0123456789ab slot=0 img={img} clk=150000000 "
        "model=6d36665f clip=9f9772db slots=32",
    ]
    printed_us = 0.0
    t_inf = 0
    run = 0
    w = 0
    rep_lost_at = 0
    skip = 0
    drop = 0
    seq_lost = 0
    rx_extra = 0
    held: str | None = None
    while run < windows:
        if skip_w is not None and w == skip_w:
            w += 1
            if advance_skip:
                skip += 1
            continue
        if ring_drop_w is not None and w == ring_drop_w and drop == 0:
            # One frame left the ring. The window still runs; its number is the next one.
            w += 1
            drop += 1
            seq_lost += 1
            rx_extra += 1
        inf = INF + (w % 7)
        t_inf += inf
        clean = _r_text(w, inf)
        if drop_w is not None and w == drop_w:
            # The window ran; its report was not queued. Later S lines carry rep_lost.
            rep_lost_at = rep_lost
        else:
            shown = clean
            if garble_w is not None and w == garble_w:
                # One echo byte inside the line, so the field no longer parses.
                shown = clean.replace(f"inf_us={inf}", f"inf_us={inf // 100}k{inf % 100:02d}")
            if glue_w is not None and w == glue_w:
                shown = "kws st" + shown
            if swap_w is not None and w == swap_w:
                held = shown
                # Report-thread time is the record, counted when the window prints.
                printed_us += _line_us(clean)
            else:
                out.append(shown)
                # Report-thread time is the record, not a shell prefix glued in front of it.
                printed_us += _line_us(clean)
                if u_after_w is not None and w == u_after_w:
                    for line in u_lines:
                        out.append(line)
                        printed_us += _line_us(line)
                if held is not None and w == swap_w + 1:
                    out.append(held)
                    held = None
        run += 1
        if run % STATS_EVERY == 0:
            t_rep = int(factor * printed_us)
            out.append(_s_text(run, t_inf, t_rep, rep_lost_at, skip, drop, seq_lost, rx_extra))
            printed_us += _line_us(out[-1])
        w += 1
    assert held is None
    return out


def with_field(line: str, name: str, value: int) -> str:
    """Replace the one `name=<int>` token on a record line."""
    found = list(re.finditer(rf"(?<!\S){re.escape(name)}=-?\d+(?!\S)", line))
    assert len(found) == 1, (name, len(found), line)
    token = found[0]
    return f"{line[:token.start()]}{name}={value}{line[token.end():]}"


def _s1(lines: list[str], s1_at: int, name: str, value: int) -> dict:
    lines[s1_at] = with_field(lines[s1_at], name, value)
    rec = kwsboard.record(lines[s1_at], "S")
    assert rec is not None, lines[s1_at]
    return rec


def _capture_w(lines: list[str], s0_at: int, s1_at: int) -> list[int]:
    ws = []
    for line in lines[s0_at + 1 : s1_at]:
        rec = kwsboard.record(line, "R")
        if rec is not None:
            ws.append(rec["w"])
    return ws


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


def test_s1_accounting_identity_broken_fails():
    lines = console()
    s0_at, s1_at, s0, s1 = pick(lines)
    rx = s1["rx"]
    s1 = _s1(lines, s1_at, "rx", rx + 1)
    assert s0["rx"] != s1["rx"]
    assert s1["rx"] == rx + 1
    with pytest.raises(AssertionError, match="invariants"):
        check_capture(lines, s0_at, s1_at, s0, s1, None)


@pytest.mark.parametrize("field", ["t_fe", "t_inf", "t_rep"])
def test_stage_time_not_advancing_fails(field):
    lines = console()
    s0_at, s1_at, s0, s1 = pick(lines)
    s1 = _s1(lines, s1_at, field, s0[field])
    assert s1[field] == s0[field]
    with pytest.raises(AssertionError, match="stage time"):
        check_capture(lines, s0_at, s1_at, s0, s1, None)


def _stage_sum(s0: dict, s1: dict) -> int:
    return (s1["t_fe"] - s0["t_fe"]) + (s1["t_inf"] - s0["t_inf"]) + (s1["t_rep"] - s0["t_rep"])


def test_stages_above_busy_fails():
    lines = console()
    s0_at, s1_at, s0, s1 = pick(lines)
    stages = _stage_sum(s0, s1)
    busy = stages - 3 * SLACK_US - 1
    up = s1["t_up"] - s0["t_up"]
    assert 0 < busy <= up
    s1 = _s1(lines, s1_at, "t_busy", s0["t_busy"] + busy)
    with pytest.raises(AssertionError, match=r"fe \+ inf \+ rep above busy"):
        check_capture(lines, s0_at, s1_at, s0, s1, None)


def test_stages_at_busy_slack_passes():
    lines = console()
    s0_at, s1_at, s0, s1 = pick(lines)
    stages = _stage_sum(s0, s1)
    busy = stages - 3 * SLACK_US
    up = s1["t_up"] - s0["t_up"]
    assert 0 < busy <= up
    s1 = _s1(lines, s1_at, "t_busy", s0["t_busy"] + busy)
    b, _notes = check_capture(lines, s0_at, s1_at, s0, s1, None)
    assert b["fe_us"] + b["inf_us"] + b["rep_us"] == b["busy_us"] + 3 * SLACK_US


def test_busy_above_up_fails():
    lines = console()
    s0_at, s1_at, s0, s1 = pick(lines)
    busy = s1["t_busy"] - s0["t_busy"]
    up = busy - SLACK_US - 1
    assert up > 0
    assert _stage_sum(s0, s1) <= busy + 3 * SLACK_US
    s1 = _s1(lines, s1_at, "t_up", s0["t_up"] + up)
    assert s1["t_up"] > s0["t_up"]
    with pytest.raises(AssertionError, match="busy above up"):
        check_capture(lines, s0_at, s1_at, s0, s1, None)


def test_busy_at_up_slack_passes():
    lines = console()
    s0_at, s1_at, s0, s1 = pick(lines)
    busy = s1["t_busy"] - s0["t_busy"]
    up = busy - SLACK_US
    assert up > 0
    assert _stage_sum(s0, s1) <= busy + 3 * SLACK_US
    s1 = _s1(lines, s1_at, "t_up", s0["t_up"] + up)
    b, _notes = check_capture(lines, s0_at, s1_at, s0, s1, None)
    assert b["busy_us"] == b["up_us"] + SLACK_US


def test_inf_us_sum_off_fails():
    lines = console()
    s0_at, s1_at, s0, s1 = pick(lines)
    windows = s1["run"] - s0["run"]
    s1 = _s1(lines, s1_at, "t_inf", s1["t_inf"] + windows + 1)
    with pytest.raises(AssertionError, match="inf_us sum"):
        check_capture(lines, s0_at, s1_at, s0, s1, None)


def test_inf_us_sum_off_by_one_window_passes():
    lines = console()
    s0_at, s1_at, s0, s1 = pick(lines)
    windows = s1["run"] - s0["run"]
    s1 = _s1(lines, s1_at, "t_inf", s1["t_inf"] + windows)
    b, _notes = check_capture(lines, s0_at, s1_at, s0, s1, None)
    assert abs(b["inf_us"] - b["inf_us_sum"]) == windows


def test_range_too_wide_with_rep_lost_fails():
    lines = console(drop_w=30, rep_lost=1)
    s0_at, s1_at, s0, s1 = pick(lines)
    assert s0["rep_lost"] == 0 and s1["rep_lost"] == 1
    prev_at = s0_at - 11
    prev = kwsboard.record(lines[prev_at], "S")
    assert prev is not None and prev["run"] == s0["run"] - STATS_EVERY
    with pytest.raises(AssertionError, match="r_count above windows"):
        check_capture(lines, prev_at, s1_at, s0, s1, None)


def test_window_numbers_not_increasing_fails():
    lines = console(swap_w=40, skip_w=55, advance_skip=True)
    s0_at, s1_at, s0, s1 = pick(lines)
    assert s0["skip"] != s1["skip"]
    assert s0["drop"] == s1["drop"] and s0["rep_lost"] == s1["rep_lost"]
    ws = _capture_w(lines, s0_at, s1_at)
    assert ws.index(41) < ws.index(40)
    with pytest.raises(AssertionError, match="not strictly increasing"):
        check_capture(lines, s0_at, s1_at, s0, s1, None)


def test_window_number_not_after_the_r_before_s0_fails():
    lines = console(skip_w=55, advance_skip=True)
    s0_at, s1_at, s0, s1 = pick(lines)
    prev_w = None
    for line in reversed(lines[:s0_at]):
        rec = kwsboard.record(line, "R")
        if rec is not None:
            prev_w = rec["w"]
            break
    assert prev_w is not None
    first = next(i for i in range(s0_at + 1, s1_at) if kwsboard.record(lines[i], "R") is not None)
    lines[first] = with_field(lines[first], "w", prev_w)
    edited = kwsboard.record(lines[first], "R")
    assert edited is not None and edited["w"] == prev_w
    ws = _capture_w(lines, s0_at, s1_at)
    assert all(ws[i] > ws[i - 1] for i in range(1, len(ws)))
    assert s0["skip"] != s1["skip"]
    with pytest.raises(AssertionError, match="not after the R line before S0"):
        check_capture(lines, s0_at, s1_at, s0, s1, None)


def test_first_window_not_right_after_s0_fails():
    lines = console(skip_w=WARMUP_R, advance_skip=False)
    s0_at, s1_at, s0, s1 = pick(lines)
    prev_w = None
    for line in reversed(lines[:s0_at]):
        rec = kwsboard.record(line, "R")
        if rec is not None:
            prev_w = rec["w"]
            break
    assert prev_w is not None and WARMUP_R == prev_w + 1
    ws = _capture_w(lines, s0_at, s1_at)
    assert len(ws) == s1["run"] - s0["run"]
    assert ws == list(range(ws[0], ws[0] + len(ws)))
    assert ws[0] == prev_w + 2
    assert s0["skip"] == s1["skip"] == 0
    with pytest.raises(AssertionError, match="first window is not the one after S0"):
        check_capture(lines, s0_at, s1_at, s0, s1, None)


def test_ring_drop_with_a_window_jump_notes_it():
    lines = console(ring_drop_w=40)
    s0_at, s1_at, s0, s1 = pick(lines)
    assert s0["drop"] == 0 and s1["drop"] == 1
    assert s1["lost"] == s0["lost"] + 1
    assert s1["rx"] == s1["proc"] + s1["drop"] + s1["lvl"]
    assert s1["lost"] <= s1["drop"]
    assert s0["skip"] == s1["skip"]
    ws = _capture_w(lines, s0_at, s1_at)
    assert len(ws) == s1["run"] - s0["run"]
    assert sum(ws[i] != ws[i - 1] + 1 for i in range(1, len(ws))) == 1
    assert any(ws[i] == ws[i - 1] + 2 for i in range(1, len(ws)))
    b, notes = check_capture(lines, s0_at, s1_at, s0, s1, None)
    assert b["r_count"] == b["windows"]
    assert any(
        n.startswith("consecutive-window check skipped") and "drop 0 -> 1" in n for n in notes
    )


def test_garbled_r_line_after_an_echo_prefix_is_unparsed():
    lines = console(garble_w=42, glue_w=42)
    s0_at, s1_at, s0, s1 = pick(lines)
    bad = [line for line in lines[s0_at + 1 : s1_at] if "inf_us=578k00" in line]
    assert len(bad) == 1 and bad[0].startswith("kws st")
    with pytest.raises(AssertionError, match="unparsed R line") as exc:
        check_capture(lines, s0_at, s1_at, s0, s1, None)
    assert "inf_us=578k00" in str(exc.value)


def test_failing_capture_still_writes_breakdown_and_uart_notes():
    lines = console()
    s0_at, s1_at, s0, s1 = pick(lines)
    s1 = _s1(lines, s1_at, "rx", s1["rx"] + 1)
    seen: list[str] = []
    with pytest.raises(AssertionError, match="invariants"):
        check_capture(lines, s0_at, s1_at, s0, s1, BAUD, note=seen.append)
    assert len(seen) == 2
    assert seen[0].startswith("windows=")
    assert seen[1].startswith("rep/line=")
    assert "bytes=" in seen[1] and f"baud={BAUD}" in seen[1]

    lines = console()
    s0_at, s1_at, s0, s1 = pick(lines)
    seen = []
    _b, notes = check_capture(lines, s0_at, s1_at, s0, s1, BAUD, note=seen.append)
    assert seen[0].startswith("windows=")
    assert seen[1:] == notes


SKIP_NOTES = [
    "skip R count and inf_us sum: the report queue dropped 1 messages",
    "consecutive-window check skipped: rep_lost 1",
]


@pytest.mark.parametrize("baud", [None, BAUD])
def test_skip_notes_reach_the_callback_once_each(baud):
    lines = console(drop_w=30, rep_lost=1)
    s0_at, s1_at, s0, s1 = pick(lines)
    seen: list[str] = []
    _b, notes = check_capture(lines, s0_at, s1_at, s0, s1, baud, note=seen.append)
    assert seen[0].startswith("windows=")
    if baud is None:
        assert notes == SKIP_NOTES
        assert seen[1:] == SKIP_NOTES
    else:
        ratio = notes[-1]
        assert ratio.startswith("rep/line=") and f"baud={BAUD}" in ratio
        assert notes == [*SKIP_NOTES, ratio]
        # The ratio goes to the callback before the checks, so ahead of the skip notes.
        assert seen[1:] == [ratio, *SKIP_NOTES]


class _Target:
    baud = BAUD


class _Ctx:
    def __init__(self, qemu: bool) -> None:
        self.qemu = qemu
        self.target = _Target()


def _note_bodies(text: str) -> list[str]:
    bodies = []
    for line in text.splitlines():
        if not line.startswith("# "):
            continue
        _stamp, _sep, body = line[2:].partition(" ")
        bodies.append(body)
    return bodies


def _drive(lines: list[str], log_path: Path, qemu: bool, console_cls=kwsboard.Console):
    q: queue.Queue[str] = queue.Queue()
    for line in lines:
        q.put(line)
    writes: list[bytes] = []
    con = console_cls(q, writes.append, log_path)

    def boot():
        return con

    try:
        test_m4_cpu.test_cpu_stage_timing(_Ctx(qemu), boot)
    finally:
        con.close()
    return writes, _note_bodies(log_path.read_text())


def _stream(qemu: bool, **options) -> list[str]:
    n = 50 if qemu else 200
    return console(windows=WARMUP_R + n + 20, **options)


@pytest.mark.parametrize("qemu", [True, False])
def test_clean_capture_sends_nothing(tmp_path, qemu):
    writes, notes = _drive(_stream(qemu), tmp_path / "capture.log", qemu)
    assert writes == []
    assert any(note.startswith("S0 ") for note in notes)
    assert any(note.startswith("S1 ") for note in notes)
    assert any(note.startswith("windows=") for note in notes)
    ratio = [note for note in notes if note.startswith("rep/line=")]
    if qemu:
        assert ratio == []
    else:
        assert len(ratio) == 1 and "bytes=" in ratio[0] and f"baud={BAUD}" in ratio[0]


@pytest.mark.parametrize("qemu", [True, False])
def test_report_loss_in_the_capture_logs_both_skip_notes(tmp_path, qemu):
    writes, notes = _drive(_stream(qemu, drop_w=30, rep_lost=1), tmp_path / "capture.log", qemu)
    assert writes == []
    for text in SKIP_NOTES:
        assert notes.count(text) == 1, (text, notes)


class _CommandOnce(kwsboard.Console):
    """Sends one shell command at the first read that starts once `when(lines)` holds."""

    def __init__(self, source, write, log_path: Path, when):
        super().__init__(source, write, log_path)
        self._when = when
        self._sent = False

    def read_until(self, pred, timeout: float) -> list[str]:
        if not self._sent and self._when(self.lines):
            self._sent = True
            self.command("kws stats")
        return super().read_until(pred, timeout)


def _r_lines(lines: list[str]) -> int:
    return sum(kwsboard.record(line, "R") is not None for line in lines)


def _s_after_warmup(lines: list[str]) -> bool:
    """True once an S line has been read after the warm-up's R lines."""
    seen = 0
    for line in lines:
        if kwsboard.record(line, "R") is not None:
            seen += 1
        elif seen >= WARMUP_R and kwsboard.record(line, "S") is not None:
            return True
    return False


def _waiting_for_s0(lines: list[str]) -> bool:
    """True from the end of the warm-up until S0 is read: the read for S0 is the next one."""
    return _r_lines(lines) >= WARMUP_R and not _s_after_warmup(lines)


@pytest.mark.parametrize("when", [_waiting_for_s0, _s_after_warmup], ids=["waiting-for-s0", "after-s0"])
def test_command_during_the_capture_is_reported(tmp_path, when):
    q: queue.Queue[str] = queue.Queue()
    for line in _stream(True):
        q.put(line)
    log_path = tmp_path / "capture.log"
    con = _CommandOnce(q, lambda _data: None, log_path, when)
    try:
        with pytest.raises(AssertionError, match="kws stats"):
            test_m4_cpu.test_cpu_stage_timing(_Ctx(True), lambda: con)
    finally:
        con.close()
    assert len(con.requests) == 1
    # S0 and S1 are logged before the command check, so a failing run still shows them.
    notes = _note_bodies(log_path.read_text())
    assert any(note.startswith("S0 ") for note in notes)
    assert any(note.startswith("S1 ") for note in notes)


def test_failing_board_capture_still_logs_breakdown_and_uart_notes(tmp_path):
    q: queue.Queue[str] = queue.Queue()
    for line in _stream(False, factor=1.6):
        q.put(line)
    log_path = tmp_path / "capture.log"
    con = kwsboard.Console(q, lambda _data: None, log_path)
    try:
        with pytest.raises(AssertionError, match=r"above 1\.5"):
            test_m4_cpu.test_cpu_stage_timing(_Ctx(False), lambda: con)
    finally:
        con.close()
    notes = _note_bodies(log_path.read_text())
    assert any(note.startswith("windows=") for note in notes)
    assert any(
        note.startswith("rep/line=") and "bytes=" in note and f"baud={BAUD}" in note for note in notes
    )


def _paired_capture(tmp_path, lines, model="6d36665f", clip="9f9772db"):
    q = queue.Queue()
    for line in lines:
        q.put(line)
    expected = [{"top_index": 2, "score": 127}]
    con = kwsboard.Console(q, lambda _data: None, tmp_path / "capture.log")
    try:
        return test_m4_npu._run(lambda _dir: con, tmp_path, expected, model, clip, BAUD)
    finally:
        con.close()


@pytest.mark.parametrize(("model", "clip", "skip_w", "passes"), [
    ("6d36665f", "9f9772db", None, True),
    ("8322bf51", "9f9772db", None, False),
    ("6d36665f", "deadbeef", None, False),
    ("6d36665f", "9f9772db", 0, False),
])
def test_paired_capture_checks_image_and_window_identity(tmp_path, model, clip, skip_w, passes):
    lines = console(windows=240, skip_w=skip_w, advance_skip=skip_w is not None, u_after_w=29)
    if passes:
        _, _, records, errors = _paired_capture(tmp_path, lines, model, clip)
        assert len(records) == 200 and not errors
    else:
        with pytest.raises(AssertionError):
            _paired_capture(tmp_path, lines, model, clip)


@pytest.mark.parametrize("revision", ["0123456789ab-dirty", "unknown"])
def test_paired_capture_requires_clean_revision(tmp_path, revision):
    lines = console(windows=240, u_after_w=29)
    lines = [line.replace("git=0123456789ab", f"git={revision}") for line in lines]
    with pytest.raises(AssertionError, match="clean firmware revision"):
        _paired_capture(tmp_path, lines)


@pytest.mark.parametrize("u_lines", [
    pytest.param((), id="missing"),
    pytest.param((U_LINE.replace("st=pass", "st=fail"),), id="fail"),
    pytest.param((U_LINE.replace("st=pass", "st=running"),), id="running"),
    pytest.param((U_LINE, U_LINE), id="duplicate-pass"),
])
def test_paired_capture_requires_passing_selftest(tmp_path, u_lines):
    lines = console(windows=240, u_after_w=29, u_lines=u_lines)
    with pytest.raises(AssertionError, match="self-test verdict"):
        _paired_capture(tmp_path, lines)


@pytest.mark.parametrize(("action", "err"), [
    pytest.param("confirmed", 0, id="confirmed-on-test-boot"),
    pytest.param("confirm_failed", -5, id="nonzero-err"),
])
def test_paired_capture_on_test_boot(tmp_path, action, err):
    verdict = U_LINE.replace("act=none err=0", f"act={action} err={err}")
    lines = console(img="test", windows=240, u_after_w=29, u_lines=(verdict,))
    if err:
        with pytest.raises(AssertionError, match="self-test verdict"):
            _paired_capture(tmp_path, lines)
    else:
        _, banner, records, errors = _paired_capture(tmp_path, lines)
        assert banner["img"] == "test"
        assert len(records) == 200 and not errors
