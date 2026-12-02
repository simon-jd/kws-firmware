"""Checks shared by the milestone tests: accounting invariants and labels vs expected_results.csv."""
from __future__ import annotations

from kwsboard import ROOT  # noqa: F401  (puts host/ on sys.path via conftest)
from kwshost.compare import compare
from kwshost.constants import SCORE_TOL, STRIDE_FRAMES
from kwshost.results import latency_stats, parse_lines
from kwshost.seqcheck import check_accounting, check_log

STRIDE = STRIDE_FRAMES


def invariants(s: dict, transport: bool = False, recovered: bool = True) -> list[str]:
    """Per-line accounting for one S snapshot. The rules live in kwshost.seqcheck.

    Identity, lost <= drop on the timer path, and rep_lost == 0 when recovered. The timer
    lower bound is a final-line rule and is not applied here.
    """
    return check_accounting(
        s,
        path="stream" if transport else "timer",
        final=False,
        report_lost=recovered,
    )


def s_lines(lines) -> list[dict]:
    """Every KWS S line in a list of console lines."""
    return parse_lines(lines).s


def invariants_all(lines, transport: bool = False, recovered: bool = True) -> list[str]:
    """The same per-line rules as invariants, on every S line. Not the final-line rules."""
    path = "stream" if transport else "timer"
    return check_log(s_lines(lines), path, last_is_final=False, report_lost=recovered)


def labels(lines: list[str], expected: list[dict]) -> tuple[object, list[str]]:
    c = compare(lines, expected)
    err = []
    if c.windows == 0:
        err.append("no comparable result windows")
    if c.mismatches:
        err.append(f"{len(c.mismatches)} label mismatches, first {sorted(c.mismatches)[:5]}")
    if c.seq_errors:
        err.append(f"{c.seq_errors} windows whose seq does not match w")
    if c.max_score_diff > SCORE_TOL:
        err.append(f"score differs by {c.max_score_diff} > {SCORE_TOL}")
    return c, err


def timing(lines: list[str]) -> dict:
    return latency_stats(parse_lines(lines).r)
