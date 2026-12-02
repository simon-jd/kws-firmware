"""Report accounting on the board: every result and S message the device posted is on the console or counted.

The inference thread posts one message per result (S field `run` counts results since boot) and an S message after
every KWS_STATS_EVERY-th result, plus one per `kws stats`. The report thread, lowest in priority, prints them in
order; a post that finds the queue full waits for a slot (KWS_REPORT_WAIT_MS), and a message for which none frees in
time is counted in rep_lost. report_errors checks printed + rep_lost == posted. Before posts waited, path 2 at 2x over
the VCOM printed 45 R and 5 S lines with run=120, rep_lost=82 (45 + 5 + 82 = 120 + 12): balanced, but 82 results lost,
which is why test_stream_2x also requires rep_lost == 0 (the last test here keeps it so).
"""

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import checks  # noqa: E402

V = "KWS V fw=0.1.0 git=be2cb6732e04 slot=-1 img=none clk=150000000 model=1a2b3c4d clip=none slots=32"


def _r(w):
    return (f"KWS R w={w} seq={99 + 10 * w} top=0 lbl=_silence_ score=127 t_last=1 t_res=2 inf_us=57800 gap=0 "
            "miss=0")


def _s(run, rep_lost):
    return (f"KWS S rx={100 + 10 * run} proc={100 + 10 * run} drop=0 lvl=0 lost=0 hwm=3 run={run} skip=0 miss=0 "
            f"ram_arena=23028 stack_min=2000 rx_bad=0 rx_ovr=0 old=0 rst=0 rep_lost={rep_lost} dfirst=0 dlast=0")


def _log(n_r, n_s, run, rep_lost):
    lines = [V, *(_r(w) for w in range(n_r)), *(_s(run, rep_lost) for _ in range(n_s))]
    return lines, checks.record(lines[-1], "S") if n_s else None


def test_the_2x_board_run_balances():
    lines, s = _log(45, 5, 120, 82)
    assert checks.report_errors(lines, s) == []


def test_nothing_lost_balances():
    lines, s = _log(120, 12, 120, 0)
    assert checks.report_errors(lines, s) == []


def test_a_missing_line_that_rep_lost_does_not_count_is_an_error():
    lines, s = _log(119, 12, 120, 0)
    errs = checks.report_errors(lines, s)
    assert errs and "131" in errs[0] and "132" in errs[0], errs
    lines, s = _log(45, 5, 120, 81)
    assert checks.report_errors(lines, s)


def test_a_requested_s_line_counts_as_posted():
    lines, s = _log(120, 13, 120, 0)
    assert checks.report_errors(lines, s)
    assert checks.report_errors(lines, s, requested=1) == []


def test_lines_of_an_earlier_boot_do_not_count():
    lines, s = _log(120, 12, 120, 0)
    earlier = [V, *(_r(w) for w in range(7)), _s(7, 0)]
    assert checks.report_errors(earlier + lines, s) == []


def _calls(fn, name):
    return [n for n in ast.walk(fn) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == name]


def test_the_2x_board_test_requires_no_lost_result():
    """test_stream_2x applies the per-line accounting with rep_lost == 0 (recovered left at its default True) to the
    final S line and to every S line, and also checks report_errors."""
    src = (ROOT / "tests" / "board" / "test_m1_input.py").read_text()
    fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "test_stream_2x")
    for name in ("invariants", "invariants_all"):
        calls = _calls(fn, name)
        assert calls, f"test_stream_2x does not call {name}"
        for c in calls:
            relaxed = [k for k in c.keywords if k.arg == "recovered"]
            assert not relaxed, f"test_stream_2x passes recovered= to {name} (line {c.lineno})"
            assert len(c.args) <= 2, f"test_stream_2x passes recovered positionally to {name} (line {c.lineno})"
    assert _calls(fn, "report_errors"), "test_stream_2x does not check report_errors"
