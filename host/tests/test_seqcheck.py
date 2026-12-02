import pytest

from kwshost import cli
from kwshost.seqcheck import check_accounting, check_sequence, check_windows


def test_seqcheck_gaps_dups_reorder():
    seqs = [0, 1, 2, 5, 6, 6, 4, 7, 8, 20]
    r = check_sequence(seqs)
    assert r.count == 10
    assert r.gaps == 2  # 3..4 then 9..19
    assert r.lost == 2 + 11 - 1  # 4 arrived late, so it is not lost
    assert r.dups == 1
    assert r.reorder == 1
    assert r.first == 0 and r.last == 20


def test_seqcheck_wrap():
    r = check_sequence([0xFFFFFFFE, 0xFFFFFFFF, 0, 1])
    assert r.gaps == 0 and r.reorder == 0 and r.lost == 0


def test_check_windows():
    # stride 10: R seqs advance by 10; a skipped window shows up as +20
    rs = [{"w": i, "seq": 99 + 10 * i, "gap": 0} for i in range(5)]
    rs.append({"w": 5, "seq": 99 + 10 * 6, "gap": 1})
    r = check_windows(rs, stride=10)
    assert r.windows == 6
    assert r.skipped == 1
    assert r.gap_windows == 1
    assert r.misaligned == 0
    rs.append({"w": 6, "seq": 99 + 10 * 7 + 3, "gap": 0})
    assert check_windows(rs, stride=10).misaligned == 1


def _w(seq, gap=0):
    return {"w": 0, "seq": seq, "gap": gap}


def _grid(start, end):
    """Inclusive on-grid seqs start, start+10, ... end."""
    return [_w(seq) for seq in range(start, end + 1, 10)]


def test_check_windows_gap_run_off_grid():
    # On-grid windows 99, 109, ..., 399, then the newest window that closed inside the hole
    # runs at seq 502 (gap=1), then the grid resumes at 509, 519.
    # Phase is 99. k(x) = floor((x - 99) / 10): k(399) = 30, k(502) = 40, k(509) = 41.
    # Nothing printed for k = 31..39 (seq 409, 419, ..., 489): 9 windows. The k = 40 window
    # is the gap run (its on-grid end would be 499), so it is not a skip.
    # 40 - 30 - 1 = 9, and 502 -> 509 -> 519 adds none.
    rs = _grid(99, 399) + [_w(502, gap=1), _w(509), _w(519)]
    r = check_windows(rs, stride=10)
    assert r.misaligned == 0
    assert r.gap_windows == 1
    assert r.skipped == 9
    assert r.restarts == 0


def test_check_windows_restart_new_stream():
    # Windows through 599, then a new stream from seq 0 (first windows 99, 109, ... again).
    rs = _grid(99, 599) + _grid(99, 119)
    r = check_windows(rs, stride=10)
    assert r.misaligned == 0
    assert r.restarts == 1


def test_check_windows_restart_other_phase():
    # Reboot mid-log, then a segment whose windows end at 106, 116, 126: a different residue
    # than 99, 109, .... The firmware puts every boundary at seq % 10 == 9 (sched.c), so this
    # is the host check's general case (alignment is per segment), not a device trace.
    rs = _grid(99, 299) + [_w(106), _w(116), _w(126)]
    r = check_windows(rs, stride=10)
    assert r.misaligned == 0
    assert r.restarts == 1


def test_check_windows_wrap_is_forward():
    # 0xFFFFFFF9 + 10 wraps to 0x00000003. The step is +10, under 2^31, so one segment.
    rs = [_w(0xFFFFFFE5), _w(0xFFFFFFEF), _w(0xFFFFFFF9), _w(0x00000003)]
    r = check_windows(rs, stride=10)
    assert r.misaligned == 0
    assert r.restarts == 0


def test_check_windows_off_phase():
    # 122 is off the phase set by 99. 129 is back on it: one misaligned window, not two.
    rs = [_w(99), _w(109), _w(122), _w(129)]
    assert check_windows(rs, stride=10).misaligned == 1


def test_check_windows_gap_does_not_move_phase():
    # The gap window at 115 is exempt and leaves the phase at 99, so 129 is aligned and 125 is not.
    assert check_windows([_w(99), _w(109), _w(115, gap=1), _w(129)], stride=10).misaligned == 0
    assert check_windows([_w(99), _w(109), _w(115, gap=1), _w(125)], stride=10).misaligned == 1

    # A segment may open with a gap window (holes before its first full window): that window is
    # off the grid too, so it must not set the phase; the first non-gap window does.
    assert check_windows([_w(115, gap=1), _w(129), _w(139)], stride=10).misaligned == 0
    assert check_windows([_w(99), _w(109), _w(3, gap=1), _w(9), _w(19)], stride=10).misaligned == 0


def _r_line(w):
    return (
        f"KWS R w={w['w']} seq={w['seq']} top=0 lbl=silence score=0 "
        f"t_last=0 t_res=0 inf_us=0 gap={w['gap']} miss=0"
    )


def test_check_cli_accepts_gap_run_and_restart(tmp_path, capsys):
    # The gap-run and the restart above, in one log, with a V line and a consistent S line.
    rs = _grid(99, 399) + [_w(502, gap=1), _w(509), _w(519)]
    rs += _grid(99, 599) + _grid(99, 119)
    lines = [
        "KWS V fw=0.1.0 git=abc123 slot=0 img=confirmed clk=150000000 model=1a2b3c4d clip=a1b2c3d4 slots=32",
        *[_r_line(w) for w in rs],
        "KWS S rx=100 proc=100 drop=0 lvl=0 lost=0 hwm=2 run=10 skip=0 miss=0",
    ]
    path = tmp_path / "run.log"
    path.write_text("\n".join(lines) + "\n")
    rc = cli.main(["check", "--log", str(path)])
    out = capsys.readouterr().out
    assert "misaligned=0" in out, out
    assert out.strip().endswith("CHECK OK"), out
    assert rc == 0


def test_check_accounting():
    ok = {"rx": 1000, "proc": 990, "drop": 7, "lvl": 3, "lost": 7}
    assert check_accounting(ok) == []
    bad = dict(ok, proc=989)
    assert any("rx" in e for e in check_accounting(bad))
    drained = dict(ok, proc=993, lvl=0)
    assert any("lost" in e for e in check_accounting(dict(drained, lost=5)))
    assert check_accounting(dict(ok, lost=5)) == [], "frame after the hole may still be queued while lvl > 0"
    errs = check_accounting(ok, sent=1004)
    assert errs == [], "transport loss is reported, not an accounting error"


# Stream at 1x, inject 400, host sends 1000 frames and stops. The last dropped frame has no
# later frame of the same stream, so the hole is never counted and lost stays one behind drop.
_STREAM_TAIL = {"rx": 1000, "proc": 673, "drop": 327, "lvl": 0, "lost": 326}


def test_check_accounting_stream_allows_trailing_drop():
    assert check_accounting(_STREAM_TAIL, path="stream") == []
    for errs in (check_accounting(_STREAM_TAIL, path="timer"), check_accounting(_STREAM_TAIL)):
        assert any("lost 326 < drop 327" in e for e in errs)


def test_check_accounting_stream_keeps_identity_and_sent():
    bad = dict(_STREAM_TAIL, proc=672)
    errs = check_accounting(bad, path="stream")
    assert any("rx 1000 !=" in e for e in errs)
    assert check_accounting(_STREAM_TAIL, path="stream", sent=1000) == []
    assert check_accounting(_STREAM_TAIL, path="stream", sent=1001) == []
    assert check_accounting(_STREAM_TAIL, path="stream", sent=999) == [
        "device rx 1000 > host sent 999"
    ]


def test_check_accounting_unknown_path():
    with pytest.raises(ValueError):
        check_accounting(_STREAM_TAIL, path="other")


# A drained timer ring with lost below drop is only an error once the run has settled.
# One period after the last drop, lvl can be 0 while the frame that reveals the hole
# has not been consumed yet.
def test_check_accounting_timer_lost_below_drop_is_final_only():
    s = {"rx": 6000, "proc": 5960, "drop": 40, "lvl": 0, "lost": 0}
    assert check_accounting(s) == [
        "lost 0 < drop 40: ring drops must show up as sequence holes"
    ]
    assert check_accounting(s, final=False) == []


def test_check_accounting_timer_lost_above_drop():
    # A hole that is not a ring drop fails on every line, settled or not.
    s = {"rx": 6000, "proc": 5960, "drop": 40, "lvl": 0, "lost": 55}
    above = ["lost 55 > drop 40: holes that are not ring drops"]
    assert check_accounting(s) == above
    assert check_accounting(s, final=False) == above
    holes = {"rx": 6000, "proc": 6000, "drop": 0, "lvl": 0, "lost": 50}
    assert check_accounting(holes) == ["lost 50 > drop 0: holes that are not ring drops"]


def test_check_accounting_stream_transport_bound():
    # 10 frames never arrived (sent 1000, rx 990) and 50 were ring drops: lost 55 is both.
    s = {"rx": 990, "proc": 940, "drop": 50, "lvl": 0, "lost": 55}
    assert check_accounting(s, path="stream", sent=1000) == []
    over = dict(s, lost=61)
    assert check_accounting(over, path="stream", sent=1000) == [
        "lost 61 > drop 50 + transport 10"
    ]
    assert check_accounting(over, path="stream") == []


def test_check_accounting_slots_and_report_lost():
    hwm = {"rx": 10, "proc": 10, "drop": 0, "lvl": 0, "lost": 0, "hwm": 33}
    assert check_accounting(hwm, slots=32) == ["hwm 33 > slots 32"]
    lvl = {"rx": 10, "proc": 5, "drop": 0, "lvl": 5, "lost": 0, "hwm": 4}
    assert check_accounting(lvl, slots=32) == ["lvl 5 > hwm 4"]
    rep = {"rx": 10, "proc": 10, "drop": 0, "lvl": 0, "lost": 0, "hwm": 1, "rep_lost": 1}
    assert check_accounting(rep, report_lost=True) == ["report queue lost 1 lines"]
    assert check_accounting(rep, report_lost=False) == []


def test_check_log_names_the_first_broken_line():
    from kwshost.seqcheck import check_log

    bad = {"rx": 412, "proc": 400, "drop": 0, "lvl": 0, "lost": 0}
    good = {"rx": 500, "proc": 500, "drop": 0, "lvl": 0, "lost": 0}
    errs = check_log([bad, good], "timer")
    assert errs == ["S line 0 (rx=412): rx 412 != proc 400 + drop 0 + lvl 0"]
    assert check_log([], "timer") == []


def test_check_log_lower_bound_is_final_only():
    from kwshost.seqcheck import check_log

    early = {"rx": 100, "proc": 100, "drop": 0, "lvl": 0, "lost": 0}
    # lvl is 0 and lost is one drop behind: legal until the run settles.
    mid = {"rx": 6000, "proc": 5960, "drop": 40, "lvl": 0, "lost": 0}
    settled = {"rx": 6100, "proc": 6060, "drop": 40, "lvl": 0, "lost": 40}
    assert check_log([early, mid, settled], "timer") == []
    errs = check_log([early, mid], "timer")
    assert errs == [
        "S line 1 (rx=6000): lost 0 < drop 40: ring drops must show up as sequence holes"
    ]
    assert check_log([early, mid], "timer", last_is_final=False) == []


def test_check_log_sent_applies_to_the_last_line_only():
    from kwshost.seqcheck import check_log

    # sent is the host's count for the whole run. An earlier line can have rx above it.
    early = {"rx": 1000, "proc": 1000, "drop": 0, "lvl": 0, "lost": 0}
    last = {"rx": 50, "proc": 50, "drop": 0, "lvl": 0, "lost": 0}
    assert check_log([early, last], "timer", sent=100) == []
    over = {"rx": 150, "proc": 150, "drop": 0, "lvl": 0, "lost": 0}
    errs = check_log([early, over], "stream", sent=100)
    assert errs == ["S line 1 (rx=150): device rx 150 > host sent 100"]


def test_settled_needs_no_new_drop_and_a_received_frame():
    from kwshost.seqcheck import settled

    earlier = {"rx": 5900, "proc": 5860, "drop": 40, "lvl": 0, "lost": 40}
    later = {"rx": 6000, "proc": 5960, "drop": 40, "lvl": 0, "lost": 40}
    assert settled(earlier, later)
    # A drop between the two lines: its hole may not be counted yet.
    assert not settled(earlier, dict(later, drop=41, proc=5959))
    # No frame received between them: the frame after the last drop may still be due.
    assert not settled(earlier, earlier)
    # rx went down: a `kws reset` or a reboot between them, not one run.
    assert not settled(later, earlier)


def test_check_accounting_missing_fields_are_errors_unless_not_strict():
    no_lvl = {"rx": 3000, "proc": 3000, "drop": 0, "lost": 0}
    assert check_accounting(no_lvl) == ["S line has no lvl"]
    no_lost = {"rx": 3000, "proc": 3000, "drop": 0, "lvl": 0}
    assert check_accounting(no_lost) == ["S line has no lost"]
    full = dict(no_lvl, lvl=0)
    # rep_lost and hwm are needed only by the rules that read them.
    assert check_accounting(full) == []
    assert check_accounting(full, report_lost=True) == ["S line has no rep_lost"]
    assert check_accounting(full, slots=32) == ["S line has no hwm"]
    # An older log without lvl: kwshost check reads it with strict=False, lvl taken as 0.
    assert check_accounting(no_lvl, strict=False) == []
    assert check_accounting(dict(no_lvl, proc=2990), strict=False) == [
        "rx 3000 != proc 2990 + drop 0 + lvl 0"
    ]


def test_check_accounting_unknown_path_keeps_the_rules_of_both_paths():
    # The trailing drop (stream) and holes that are not ring drops (timer error) are both allowed.
    assert check_accounting(_STREAM_TAIL, path="unknown") == []
    holes = {"rx": 6000, "proc": 6000, "drop": 0, "lvl": 0, "lost": 50}
    assert check_accounting(holes, path="unknown") == []
    # Identity and both sent bounds hold on either path.
    assert check_accounting(dict(holes, proc=5990), path="unknown") == [
        "rx 6000 != proc 5990 + drop 0 + lvl 0"
    ]
    assert check_accounting(holes, path="unknown", sent=6020) == [
        "lost 50 > drop 0 + transport 20"
    ]
    assert check_accounting(holes, path="unknown", sent=5999) == [
        "device rx 6000 > host sent 5999",
        "lost 50 > drop 0 + transport 0",
    ]
    assert check_accounting(holes, path="unknown", sent=6050) == []


def test_settled_needs_more_frames_received_than_the_ring_holds():
    """Every frame received since `earlier` entered the ring (drop unchanged). Only once more arrived than the ring
    holds now has the first of them been consumed, and with it the frame after the last drop."""
    from kwshost.seqcheck import settled

    earlier = {"rx": 4980, "proc": 4086, "drop": 887, "lvl": 7, "lost": 887}
    assert settled(earlier, {"rx": 5057, "proc": 4163, "drop": 887, "lvl": 7, "lost": 887})  # 77 > 7
    assert not settled(earlier, {"rx": 4987, "proc": 4093, "drop": 887, "lvl": 7, "lost": 887})  # 7 = lvl
    assert settled(earlier, {"rx": 4988, "proc": 4094, "drop": 887, "lvl": 7, "lost": 887})  # 8 > 7
    assert not settled(earlier, {"rx": 4985, "proc": 4091, "drop": 887, "lvl": 7, "lost": 887})


def test_a_settled_line_takes_the_timer_lower_bound_at_any_lvl():
    """The recovered S lines of the slow-consumer tests have lvl 7 on QEMU and about 5 on the board, so a lower
    bound gated on lvl == 0 never ran there. `settled=True` (the caller checked `settled`) applies it at any lvl."""
    s = {"rx": 5057, "proc": 4163, "drop": 887, "lvl": 7, "lost": 0}
    want = ["lost 0 < drop 887: ring drops must show up as sequence holes"]
    assert check_accounting(s, final=True, settled=True) == want
    assert check_accounting(s, final=True) == []  # not shown settled: lvl 7 may still hold the frame after a drop
    assert check_accounting(s, final=False, settled=True) == []  # final gates every final-line rule
    assert check_accounting(dict(s, lost=887), final=True, settled=True) == []
    assert check_accounting(s, path="stream", final=True, settled=True) == []  # no lower bound on the stream path
