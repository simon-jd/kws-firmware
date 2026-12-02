"""tests/board/checks.py is the per-line subset of kwshost.seqcheck."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import checks  # noqa: E402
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
