"""Functional tests of the timer-input pipeline on QEMU (mps2/an521/cpu0).

Tolerance: labels must match expected_results.csv exactly (row w mod 120) and
scores may differ by at most SCORE_TOL output LSBs (CMSIS-NN kernels vs the
TFLite reference interpreter; docs/results/m1.md gives the largest difference
seen on the board). Windows that hold a sequence gap (gap=1, silence-filled)
are not scored.
"""
from __future__ import annotations

from kwshost.compare import compare
from kwshost.constants import SCORE_TOL, STRIDE_FRAMES, WINDOW_FRAMES
from kwshost.results import parse_line
from kwshost.seqcheck import check_accounting

CLEAN_WINDOWS = 300  # 30 s of clip, 2.5 passes over the 12 s clip


def window_identity(s: dict[str, int]) -> int:
    """Windows closed so far: one per stride boundary after the first full window."""
    return (s["proc"] + s["lost"]) // STRIDE_FRAMES - (WINDOW_FRAMES // STRIDE_FRAMES - 1)


def check_invariants(s: dict[str, int], slots: int, final: bool = False) -> None:
    """`final`: s is settled (no drop since the frames before it), so the timer lower bound applies."""
    errs = check_accounting(s, "timer", final=final, slots=slots, report_lost=True)
    assert not errs, errs
    # Window identity holds only for one stream from seq 0 without `kws reset`.
    assert s["run"] + s["skip"] == window_identity(s), s


def assert_matches(lines, expected) -> None:
    c = compare(lines, expected)
    assert c.windows > 0
    assert not c.mismatches, sorted(c.mismatches)[:10]
    assert c.seq_errors == 0
    assert c.max_score_diff <= SCORE_TOL


def test_clean_run_matches_expected(console, expected):
    lines = console.results(CLEAN_WINDOWS)
    c = compare(lines, expected)
    assert c.gap_windows == 0
    assert c.windows == CLEAN_WINDOWS
    assert_matches(lines, expected)
    ws = [parse_line(l)[1]["w"] for l in lines]
    assert ws == list(range(ws[0], ws[0] + CLEAN_WINDOWS)), "every window must run"

    s = console.stats()
    check_invariants(s, console.banner["slots"], final=True)  # a clean run: no drop to wait for
    assert s["drop"] == s["lost"] == s["skip"] == s["miss"] == 0, s
    assert 0 < s["ram_arena"] <= 32768, s


def test_overload_then_recovery(console, expected):
    console.results(20)

    # 200 ms extra per inference: the consumer falls behind, the ring fills and drops,
    # windows over the backlog limit are skipped, the ones that run miss the 100 ms deadline.
    console.command("kws inject 200")
    over = console.results(30)
    s1 = console.stats()
    check_invariants(s1, console.banner["slots"])
    assert s1["drop"] > 0 and s1["lost"] > 0, s1
    assert s1["skip"] > 0 and s1["miss"] > 0, s1
    assert s1["hwm"] == console.banner["slots"], s1  # the ring filled up
    assert any("gap=1" in l for l in over)
    assert any("miss=1" in l for l in over)

    console.command("kws inject 0")
    console.results(30)  # backlog drains, the last gap leaves the 1 s window
    s2 = console.stats()
    check_invariants(s2, console.banner["slots"])

    rec = console.results(150)
    assert all(" gap=0 miss=0" in l for l in rec), [l for l in rec if "gap=0 miss=0" not in l][:3]
    assert_matches(rec, expected)

    s3 = console.stats()
    check_invariants(s3, console.banner["slots"], final=True)  # 150 windows with no gap since the drops
    assert s3["lost"] == s3["drop"], s3
    for k in ("drop", "lost", "skip", "miss"):
        assert s3[k] == s2[k], (k, s2, s3)
    assert s3["run"] > s2["run"]
