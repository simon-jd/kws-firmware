"""tests/board/checks.py is the per-line subset of kwshost.seqcheck."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import checks  # noqa: E402
from kwshost.constants import SCORE_TOL, STRIDE_FRAMES, WINDOW_FRAMES  # noqa: E402
from kwshost.seqcheck import check_accounting  # noqa: E402

# Drained snapshots: lost below drop, lost above drop, and holes with no ring drops.
_SNAPSHOTS = [
    {"rx": 6000, "proc": 5960, "drop": 40, "lvl": 0, "lost": 0, "rep_lost": 0},
    {"rx": 6000, "proc": 5960, "drop": 40, "lvl": 0, "lost": 55, "rep_lost": 0},
    {"rx": 6000, "proc": 6000, "drop": 0, "lvl": 0, "lost": 50, "rep_lost": 0},
    {"rx": 6000, "proc": 6000, "drop": 0, "lvl": 0, "lost": 0, "rep_lost": 1},
]


def test_invariants_matches_seqcheck():
    for s in _SNAPSHOTS:
        for transport, path in ((False, "timer"), (True, "stream")):
            for recovered in (True, False):
                got = checks.invariants(s, transport=transport, recovered=recovered)
                want = check_accounting(s, path=path, final=False, report_lost=recovered)
                assert got == want, (s, transport, recovered, got, want)


def _s_line(rx, proc, drop, lvl, lost):
    return (
        f"KWS S rx={rx} proc={proc} drop={drop} lvl={lvl} lost={lost} "
        f"hwm=1 run=1 skip=0 miss=0 rep_lost=0"
    )


def test_invariants_all_reports_a_bad_mid_run_line():
    lines = [
        "# 12:00:00 note about the run",
        "boot banner",
        _s_line(412, 400, 0, 0, 0),
        "KWS R w=0 seq=9 top=0 lbl=silence score=0 t_last=0 t_res=0 inf_us=0 gap=0 miss=0",
        _s_line(500, 500, 0, 0, 0),
    ]
    assert len(checks.s_lines(lines)) == 2
    assert checks.s_lines(lines)[0]["rx"] == 412
    errs = checks.invariants_all(lines)
    assert errs == ["S line 0 (rx=412): rx 412 != proc 400 + drop 0 + lvl 0"]


# F11's example: drained, no new drop since the line before it, and lost one full drop count short.
_BEFORE = {"rx": 5900, "proc": 5860, "drop": 40, "lvl": 0, "lost": 0, "miss": 3, "rep_lost": 0}
_SETTLED = {"rx": 6000, "proc": 5960, "drop": 40, "lvl": 0, "lost": 0, "miss": 3, "rep_lost": 0}


def test_invariants_final_matches_seqcheck():
    for s in _SNAPSHOTS + [_SETTLED]:
        for transport, path in ((False, "timer"), (True, "stream")):
            got = checks.invariants(s, transport=transport, final=True)
            want = check_accounting(s, path=path, final=True, report_lost=True, settled=True)
            assert got == want, (s, transport, got, want)


def test_a_settled_recovery_applies_the_timer_lower_bound():
    """The S line test_slow_consumer accepts as recovered gets the final-line rules, as kwshost check does."""
    assert checks.recovered(_BEFORE, _SETTLED)
    assert checks.invariants(_SETTLED) == []  # the per-line rules alone pass it
    assert checks.invariants(_SETTLED, final=True) == [
        "lost 0 < drop 40: ring drops must show up as sequence holes"
    ]
    good = dict(_SETTLED, lost=40)
    assert checks.recovered(_BEFORE, good) and checks.invariants(good, final=True) == []


def test_recovered_needs_a_drained_backlog_no_new_miss_or_drop_and_frames():
    assert not checks.recovered(_BEFORE, dict(_SETTLED, lvl=checks.STRIDE + 1, proc=5949))
    assert checks.recovered(_BEFORE, dict(_SETTLED, lvl=checks.STRIDE, proc=5950))
    assert not checks.recovered(_BEFORE, dict(_SETTLED, miss=4))
    assert not checks.recovered(_BEFORE, dict(_SETTLED, drop=41, proc=5959))
    assert not checks.recovered(_BEFORE, dict(_BEFORE))  # no frame received in between


def test_last_settled_compares_the_last_two_s_lines():
    def line(s):
        return " ".join(["KWS S"] + [f"{k}={v}" for k, v in s.items()] + ["hwm=1", "run=1", "skip=0"])

    assert checks.settled_last([line(_BEFORE), "KWS R junk", line(_SETTLED)])
    assert not checks.settled_last([line(_SETTLED)])
    assert not checks.settled_last([line(_BEFORE), line(dict(_SETTLED, drop=41, proc=5959))])


def test_missing_frozen_s_fields_fail_the_board_checks():
    """lvl= and rep_lost= are frozen S fields. Before P13 a missing lvl raised KeyError in invariants."""
    no_lvl = {"rx": 3000, "proc": 3000, "drop": 0, "lost": 0, "rep_lost": 0}
    assert checks.invariants(no_lvl) == ["S line has no lvl"]
    no_rep = {"rx": 3000, "proc": 3000, "drop": 0, "lvl": 0, "lost": 0}
    assert checks.invariants(no_rep) == ["S line has no rep_lost"]
    assert checks.invariants(no_rep, recovered=False) == []
    line = "KWS S rx=3000 proc=3000 drop=0 lost=0 hwm=3 run=291 skip=0 miss=0 rep_lost=0"
    assert checks.invariants_all([line]) == ["S line 0 (rx=3000): S line has no lvl"]


def test_a_recovered_line_with_frames_still_queued_gets_the_lower_bound():
    """The reviewer's QEMU line: drained to lvl 7, no new drop since the S line before, lost 0 against drop 887.
    recovered() accepts it, and invariants(final=True) must then report the uncounted drops."""
    before = {"rx": 4980, "proc": 4086, "drop": 887, "lvl": 7, "lost": 0, "miss": 50, "rep_lost": 0}
    line = {"rx": 5057, "proc": 4163, "drop": 887, "lvl": 7, "lost": 0, "miss": 50, "rep_lost": 0}
    assert checks.recovered(before, line)
    assert checks.invariants(line, final=True) == [
        "lost 0 < drop 887: ring drops must show up as sequence holes"
    ]
    assert checks.invariants(dict(line, lost=887), final=True) == []
    # fewer frames received since `before` than the ring holds: not settled, so not recovered yet
    assert not checks.recovered(before, dict(line, rx=4987, proc=4093))
    assert not checks.settled_last([_line(before), _line(dict(line, rx=4987, proc=4093))])


def _line(s):
    return " ".join(["KWS S"] + [f"{k}={v}" for k, v in s.items()] + ["hwm=8", "run=1", "skip=0"])


# `kernel thread stacks` replies (Zephyr's kernel shell, subsys/shell/modules/kernel_service/thread/stacks.c):
# one line per thread, name padded to 32, then the interrupt stack as "IRQ 00". The shell's prompt and colour
# codes can come in front of a line, and the report thread can print in between.
_STACKS = [
    "\x1b[1;32mkws> \x1b[m0x30010a40 shell_uart                       (real size 2048):\tunused  880\tusage 1168 / 2048 (57 %)",
    "0x3000fe28 kws_report                       (real size 2048):\tunused 1196\tusage  852 / 2048 (41 %)",
    "KWS R w=201 seq=2109 top=7 lbl=right score=127 t_last=21134007 t_res=21192460 inf_us=57809 gap=0 miss=0",
    "0x3000f0e8 kws_infer                        (real size 4096):\tunused 2212\tusage 1884 / 4096 (45 %)",
    "0x30012868 idle                             (real size  320):\tunused  256\tusage   64 /  320 (20 %)",
    "0x30013c28 IRQ 00                           (real size 2048):\tunused 1560\tusage  488 / 2048 (23 %)",
]


def test_stack_usage_reads_every_thread_and_the_irq_stack():
    got = checks.stack_usage(_STACKS)
    assert got == {
        "shell_uart": {"size": 2048, "unused": 880, "used": 1168},
        "kws_report": {"size": 2048, "unused": 1196, "used": 852},
        "kws_infer": {"size": 4096, "unused": 2212, "used": 1884},
        "idle": {"size": 320, "unused": 256, "used": 64},
        "IRQ 00": {"size": 2048, "unused": 1560, "used": 488},
    }


def test_stack_usage_rejects_a_line_whose_numbers_disagree():
    """used + unused must be the size: a line mixed with other output is not taken as a watermark."""
    bad = "0x3000f0e8 kws_infer                        (real size 4096):\tunused 2212\tusage 1884 / 4069 (45 %)"
    assert checks.stack_usage([bad]) == {}
    cut = "0x3000f0e8 kws_infer                        (real size 4096):\tunused 22KWS R w=3 seq=1"
    assert checks.stack_usage([cut]) == {}


def test_stack_errors_name_a_full_or_missing_stack():
    got = checks.stack_usage(_STACKS)
    assert checks.stack_errors(got, ["kws_infer", "kws_report", "IRQ 00"]) == []
    assert checks.stack_errors(got, ["kws_infer", "main"]) == ["no stack line for main"]
    full = dict(got, kws_report={"size": 2048, "unused": 0, "used": 2048})
    assert checks.stack_errors(full, ["kws_report"]) == ["kws_report: no unused stack left (2048 of 2048 B used)"]


def _stacks_console(tmp_path, replies):
    """A Console whose `kernel thread stacks` request queues the next reply (a list of lines)."""
    import queue

    import kwsboard

    q: queue.Queue = queue.Queue()
    sent = []

    def write(data: bytes) -> None:
        sent.append(data)
        if b"kernel thread stacks" in data and replies:
            for line in replies.pop(0):
                q.put(line)

    return kwsboard.Console(q, write, tmp_path / "stacks.log"), sent


def test_read_stacks_asks_again_when_a_line_was_cut(tmp_path):
    """On the board the report thread prints R lines while the shell prints the reply, so a stack line can be cut
    (2026-12-02T182005Z-test_peak_ram.log: kws_report's line ends in the middle of a KWS R line). Ask again until
    every stack named has a clean line."""
    cut = ("0x300086e8 kws_report                       (real size 2048):\tunused 1408\tusage  640 / 2KWS R w=97 "
           "seq=1069 top=10 lbl=stop score=117 t_last=10734009 t_res=10792522 inf_us=57820 gap=0 miss=0")
    first = [_STACKS[0], cut, _STACKS[3], _STACKS[5]]
    second = [_STACKS[0], _STACKS[1], _STACKS[3], _STACKS[5]]
    con, sent = _stacks_console(tmp_path, [first, second])
    try:
        got = checks.read_stacks(con, ["kws_infer", "kws_report", "IRQ 00"], tries=3, wait=0.2)
    finally:
        con.close()
    assert len(sent) == 2
    assert got["kws_report"] == {"size": 2048, "unused": 1196, "used": 852}
    assert not checks.stack_errors(got, ["kws_infer", "kws_report", "IRQ 00"])


def test_read_stacks_stops_after_its_tries(tmp_path):
    cut = "0x300086e8 kws_report                       (real size 2048):\tunused 1408\tusage  640 / 2KWS R w=97"
    con, sent = _stacks_console(tmp_path, [[cut, _STACKS[5]]] * 4)
    try:
        got = checks.read_stacks(con, ["kws_report"], tries=2, wait=0.2)
    finally:
        con.close()
    assert len(sent) == 2
    assert checks.stack_errors(got, ["kws_report"]) == ["no stack line for kws_report"]


def _r(w, inf_us):
    return (f"KWS R w={w} seq={w * 10} top=2 lbl=yes score=100 t_last={w * 100000} t_res={w * 100000 + 58000} "
            f"inf_us={inf_us} gap=0 miss=0")


def test_inference_us_reads_every_r_line_and_nothing_else():
    lines = ["# 12:00:00.000 note", _r(1, 57800), "KWS S rx=1 proc=1 drop=0 lvl=0 lost=0 hwm=1 run=1 skip=0 miss=0",
             _r(2, 57810), "kws> "]
    assert checks.inference_us(lines) == [57800, 57810]


def test_inference_change_accepts_the_same_speed_and_rejects_a_slowdown():
    fast = [57800, 57806, 57810, 57813, 57796]
    assert checks.inference_change(fast, [57805] * 5) is None
    # The board after a flash write with the cache held cleared: about 296 ms per window.
    err = checks.inference_change(fast, [296000, 296100, 296200, 295960, 296190])
    assert err is not None and "5.12x" in err, err
    # The limit is relative to the median before, in both directions.
    assert checks.inference_change([100000] * 5, [102000] * 5) is None
    assert checks.inference_change([100000] * 5, [102001] * 5) is not None
    assert checks.inference_change([100000] * 5, [97999] * 5) is not None


def test_inference_change_needs_enough_lines_on_both_sides():
    assert "too few" in checks.inference_change([57800] * 4, [57800] * 5)
    assert "too few" in checks.inference_change([57800] * 5, [])


_MCUBOOT = [
    "*** Booting MCUboot 725d63c9d5bc ***",
    "I: Starting bootloader",
    "I: Image index: 0, Swap type: test",
]


def _timed(lines, t0=100.0, dt=0.1):
    return [(t0 + k * dt, l) for k, l in enumerate(lines)]


def test_swap_cut_finds_a_reset_inside_the_swap():
    lines = _timed(_MCUBOOT + [checks.SWAP_START, " *** Using Zephyr OS build 41d10b597304 ***", *_MCUBOOT[:2],
                              "I: Primary image: magic=good, swap_type=0x2, copy_done=0x3, image_ok=0x3",
                              checks.SWAP_START, checks.MCUBOOT_JUMP, "*** Booting Zephyr OS build 41d10b597304 ***"])
    got = checks.swap_cut(lines)
    assert got == checks.SwapCut(swap_s=100.3, boot_s=100.5, resumed=True, jump_s=lines[9][0], boots=1), got


def test_swap_cut_rejects_a_swap_that_finished_before_the_reset():
    lines = _timed(_MCUBOOT + [checks.SWAP_START, "I: Bootloader chainload address offset: 0x14000",
                              checks.MCUBOOT_JUMP, *_MCUBOOT])
    got = checks.swap_cut(lines)
    assert isinstance(got, str) and got.startswith("the swap finished"), got


def test_swap_cut_needs_a_swap_a_boot_and_a_later_jump():
    assert checks.swap_cut(_timed(_MCUBOOT)) == "no swap start line"
    assert checks.swap_cut(_timed(_MCUBOOT + [checks.SWAP_START])) == "no boot and no jump after the swap start"
    assert checks.swap_cut(_timed(_MCUBOOT + [checks.SWAP_START] + _MCUBOOT)) == "no jump to the image after the cut"


def test_swap_cut_reports_a_boot_that_did_not_resume_the_swap():
    lines = _timed(_MCUBOOT + [checks.SWAP_START] + _MCUBOOT[:2] + [checks.MCUBOOT_JUMP])
    got = checks.swap_cut(lines)
    assert isinstance(got, checks.SwapCut) and got.resumed is False and got.boots == 1


def _scored(w: int, top: int, score: int) -> str:
    seq = STRIDE_FRAMES * w + (WINDOW_FRAMES - 1)
    return (f"KWS R w={w} seq={seq} top={top} lbl=x score={score} "
            f"t_last=1 t_res=2 inf_us=3 gap=0 miss=0")


def test_score_tolerance_accepts_the_limit_and_rejects_one_past_it():
    """Exactly SCORE_TOL passes; SCORE_TOL + 1 fails. `>` changed to `>=` fails the first."""
    expected = [{"w": "0", "top_index": "2", "score": "40"}]
    _c, err = checks.labels([_scored(0, 2, 40 + SCORE_TOL)], expected)
    assert err == []
    _c, err = checks.labels([_scored(0, 2, 40 + SCORE_TOL + 1)], expected)
    assert err == [f"score differs by {SCORE_TOL + 1} > {SCORE_TOL}"]
