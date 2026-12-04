"""A failed inference prints KWS E and posts no result (QEMU, mps2/an521/cpu0).

The image is built with CONFIG_KWS_TEST_INFER_FAIL_EVERY=5 (app/sample.yaml,
kws.app.infer_fail): kws_infer_run returns -EIO on every 5th window, before the
output copy. That window must not get an R line, so the upgrade self-test, which
is fed only posted results, never sees it. The other windows still match
expected_results.csv. A periodic S line is still posted for a failed window.
"""
from __future__ import annotations

import re

from kwshost.compare import compare
from kwshost.constants import SCORE_TOL, STRIDE_FRAMES, WINDOW_FRAMES
from kwshost.results import parse_lines

# Same value as the scenario's extra config. Call 5, 10, 15, ... fail (1-based).
EVERY = 5
SELFTEST_WINDOWS = 30  # CONFIG_KWS_SELFTEST_WINDOWS
_FAIL = re.compile(r"infer failed seq=(\d+)")


def _window(seq: int) -> int:
    return (seq + 1) // STRIDE_FRAMES - WINDOW_FRAMES // STRIDE_FRAMES


def test_failed_inference_posts_no_result(console, expected):
    lines = console.read_until(lambda l: "KWS U st=" in l, timeout=180)
    log = parse_lines(lines)
    assert log.e, "expected KWS E infer failed lines"
    failed = []
    for text in log.e:
        m = _FAIL.fullmatch(text)
        assert m, text
        failed.append(int(m.group(1)))

    r_seqs = {r["seq"] for r in log.r}
    overlap = sorted(set(failed) & r_seqs)
    assert not overlap, f"failed seq posted a result: {overlap}"

    c = compare(lines, expected)
    assert c.windows >= SELFTEST_WINDOWS
    assert not c.mismatches, sorted(c.mismatches)[:5]
    assert c.seq_errors == 0
    assert c.max_score_diff <= SCORE_TOL

    decided = [u for u in log.u if u["st"] != "running"]
    assert decided, "no decided KWS U line"
    u = decided[0]
    assert (u["st"], u["bad"], u["checked"]) == ("pass", 0, SELFTEST_WINDOWS), u

    checked = [r for r in log.r if not r["gap"]][:SELFTEST_WINDOWS]
    assert len(checked) == SELFTEST_WINDOWS
    failed_w = {_window(seq) for seq in failed}
    assert not ({r["w"] for r in checked} & failed_w), "self-test saw a failed window"
    last_w = checked[-1]["w"]
    # One call per window from w=0, no skip: the Nth call is window N-1.
    present = {r["w"] for r in checked} | {w for w in failed_w if w <= last_w}
    assert present == set(range(last_w + 1))
    checked_w = {r["w"] for r in checked}
    for w in range(last_w + 1):
        if (w + 1) % EVERY == 0:
            assert w in failed_w and w not in checked_w
        else:
            assert w in checked_w

    assert log.s, "a failed window must still post the periodic KWS S line"
