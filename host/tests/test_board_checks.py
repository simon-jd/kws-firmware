"""tests/board/checks.py is the per-line subset of kwshost.seqcheck."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import checks  # noqa: E402
from kwshost.seqcheck import check_accounting  # noqa: E402

# Drained snapshots: lost below drop, lost above drop, and holes with no ring drops.
_SNAPSHOTS = [
    {"rx": 6000, "proc": 5960, "drop": 40, "lvl": 0, "lost": 0},
    {"rx": 6000, "proc": 5960, "drop": 40, "lvl": 0, "lost": 55},
    {"rx": 6000, "proc": 6000, "drop": 0, "lvl": 0, "lost": 50},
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
        f"hwm=1 run=1 skip=0 miss=0"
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
