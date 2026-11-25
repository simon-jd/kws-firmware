"""Checks shared by the milestone tests: accounting invariants and labels vs expected_results.csv."""
from __future__ import annotations

from kwsboard import ROOT  # noqa: F401  (puts host/ on sys.path via conftest)
from kwshost.compare import compare
from kwshost.results import latency_stats, parse_lines

SCORE_TOL = 3
STRIDE = 10


def invariants(s: dict, transport: bool = False, recovered: bool = True) -> list[str]:
    """Consumer-side accounting (see lib/kwscore/include/kws/sched.h); empty list when consistent.

    On the timer path every lost seq is a ring drop (lost <= drop; lost < drop only while dropped seqs are
    still ahead of the consumer). On the stream path seqs can also be lost in transport (transport=True).
    """
    err = []
    if s["rx"] != s["proc"] + s["drop"] + s["lvl"]:
        err.append(f"rx {s['rx']} != proc {s['proc']} + drop {s['drop']} + lvl {s['lvl']}")
    if not transport and s["lost"] > s["drop"]:
        err.append(f"lost {s['lost']} > drop {s['drop']}")
    if recovered and s.get("rep_lost", 0) != 0:
        err.append(f"report queue lost {s['rep_lost']} lines")
    return err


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
