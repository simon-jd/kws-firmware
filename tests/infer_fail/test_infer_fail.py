"""A failed inference prints KWS E, posts no KWS R line, and is a bad self-test window.

QEMU (mps2/an521/cpu0). The image's CONFIG_KWS_TEST_INFER_FAIL_EVERY (app/sample.yaml,
kws.app.infer_fail and kws.app.infer_fail_all) makes kws_infer_run return -EIO on
every Nth call, before the output copy. That window must not get an R line. The
upgrade self-test still counts it as checked and bad, so the verdict fails once
bad exceeds CONFIG_KWS_SELFTEST_MAX_BAD. The other windows still match
expected_results.csv. A periodic S line is still posted for a failed window.
QEMU has no MCUboot, so the verdict's act is none and the app keeps running.
"""
from __future__ import annotations

import re
from pathlib import Path

from kwshost.compare import compare
from kwshost.constants import SCORE_TOL, STRIDE_FRAMES, WINDOW_FRAMES
from kwshost.results import parse_lines

SELFTEST_WINDOWS = 30  # R lines still required when some windows do produce a result
NO_RESULT = 255  # KWS_SELFTEST_NO_RESULT: a failed inference has no top label
_FEW_WINDOWS = 10  # EVERY=1: the U line has to appear within the first few windows
_FAIL = re.compile(r"infer failed seq=(\d+)")


def _window(seq: int) -> int:
    return (seq + 1) // STRIDE_FRAMES - WINDOW_FRAMES // STRIDE_FRAMES


def _config_int(dut, key: str) -> int:
    """Integer from the image twister built for this test (zephyr/.config).

    The build directory is the one the harness gave `dut`, the same device the
    console fixture in conftest.py reads.
    """
    cfg = Path(dut.device_config.app_build_dir) / "zephyr" / ".config"
    m = re.search(rf"^{re.escape(key)}=(\d+)\s*$", cfg.read_text(), re.M)
    assert m, f"{key} missing in {cfg}"
    return int(m.group(1))


def _r_count(lines) -> int:
    return sum(1 for line in lines if "KWS R " in line)


def _checked(log, every: int, bad_n: int) -> int:
    """Windows counted when the bad_n-th failed inference is fed.

    No sequence gap: that is bad_n * every (windows 0 .. decision, every one counted).
    A gap window is not counted unless its inference failed. QEMU's timer path has
    none; if one shows up, count it off the R lines instead of that product.
    """
    decision_w = bad_n * every - 1
    failed_w = set()
    for text in log.e:
        m = _FAIL.fullmatch(text)
        if m is None:
            continue
        w = _window(int(m.group(1)))
        if w <= decision_w:
            failed_w.add(w)
    r_by_w = {}
    for r in log.r:
        if r["w"] <= decision_w and r["w"] not in r_by_w:
            r_by_w[r["w"]] = r
    if not any(r["gap"] for r in r_by_w.values()):
        return bad_n * every
    checked = 0
    for w in range(decision_w + 1):
        if w in failed_w:
            checked += 1
        elif w in r_by_w and not r_by_w[w]["gap"]:
            checked += 1
    return checked


def test_failed_inference_posts_no_result(console, expected, dut):
    every = _config_int(dut, "CONFIG_KWS_TEST_INFER_FAIL_EVERY")
    max_bad = _config_int(dut, "CONFIG_KWS_SELFTEST_MAX_BAD")
    assert every >= 1
    # Calls every, 2*every, ... fail (1-based): windows every-1, 2*every-1, ...
    bad_n = max_bad + 1
    first_bad_w = every - 1
    want = int(expected[first_bad_w % len(expected)]["top_index"])

    e_before_u: list[str] = []

    def until_verdict(line: str) -> bool:
        if _FAIL.search(line):
            e_before_u.append(line)
        if "KWS U st=" in line and "st=running" not in line:
            return True
        if every == 1 and len(e_before_u) > _FEW_WINDOWS:
            raise AssertionError(
                f"no decided KWS U within the first few windows ({len(e_before_u)} E lines)"
            )
        return False

    console.read_until(until_verdict, timeout=180)

    if every == 1:
        assert _r_count(console.lines) == 0, "every window failed: a KWS R line before the verdict"
        extra_e: list[str] = []

        def ten_more(line: str) -> bool:
            if "KWS R " in line:
                raise AssertionError(f"KWS R line after an all-fail verdict: {line.strip()}")
            if _FAIL.search(line):
                extra_e.append(line)
            return len(extra_e) >= 10

        console.read_until(ten_more, timeout=60)
        assert _r_count(console.lines) == 0
    else:

        def enough_results(line: str) -> bool:
            return _r_count(console.lines) >= SELFTEST_WINDOWS

        console.read_until(enough_results, timeout=180)

    lines = console.lines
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

    decided = [u for u in log.u if u["st"] != "running"]
    assert decided, "no decided KWS U line"
    u = decided[0]
    assert (
        u["st"],
        u["bad"],
        u["checked"],
        u["first_bad_w"],
        u["got"],
        u["want"],
        u["act"],
        u["err"],
    ) == ("fail", bad_n, _checked(log, every, bad_n), first_bad_w, NO_RESULT, want, "none", 0), u

    if every == 1:
        assert not log.r, "every window failed: no KWS R line"
    else:
        c = compare(lines, expected)
        assert c.windows >= SELFTEST_WINDOWS
        assert not c.mismatches, sorted(c.mismatches)[:5]
        assert c.seq_errors == 0
        assert c.max_score_diff <= SCORE_TOL

        checked = [r for r in log.r if not r["gap"]][:SELFTEST_WINDOWS]
        assert len(checked) == SELFTEST_WINDOWS
        failed_w = {_window(seq) for seq in failed}
        assert not ({r["w"] for r in checked} & failed_w), "a failed window posted a result"
        last_w = checked[-1]["w"]
        # One call per window from w=0, no skip: the Nth call is window N-1.
        present = {r["w"] for r in checked} | {w for w in failed_w if w <= last_w}
        assert present == set(range(last_w + 1))
        checked_w = {r["w"] for r in checked}
        for w in range(last_w + 1):
            if (w + 1) % every == 0:
                assert w in failed_w and w not in checked_w
            else:
                assert w in checked_w

    assert log.s, "a failed window must still post the periodic KWS S line"
