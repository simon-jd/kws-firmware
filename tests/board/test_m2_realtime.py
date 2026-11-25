"""M2: real-time measurements on the fixed model, clip and clock (Task 11)."""
from __future__ import annotations

import pytest
from checks import STRIDE, invariants, labels, timing
from kwsboard import S_RE, kv

pytestmark = pytest.mark.m2

FEATURE_TOL = 1  # INT8 LSB: float rounding differences between the host and the M33 front end


def test_inference_and_latency(ctx, boot, expected):
    """N windows: inference time, last-frame-to-result latency, miss ratio, labels vs expected."""
    n = 100 if ctx.qemu else 1000
    con = boot()
    v = con.banner()
    lines = con.read_until(lambda l: f"KWS R w={n - 1} " in l, timeout=60 + n * 0.2)
    s = con.stats()
    t = timing(lines)
    con.note(f"clk {v['clk']} timing {t}")
    con.note(f"S {s}")
    assert t["n"] >= n - s["skip"]
    assert not invariants(s), invariants(s)
    c, err = labels(lines, expected)
    assert not err, err
    if not ctx.qemu:
        assert t["miss_ratio"] == 0.0, t
        assert t["lat_max_us"] < 2 * STRIDE * 10_000, t  # result within two strides of its last frame


def test_features_match_host(ctx, boot, expected_features):
    """The device's INT8 input features equal the host build of the same front end (+-1 LSB)."""
    con = boot()
    con.banner()
    con.read_until(lambda l: "KWS R w=0 " in l, timeout=60)
    w, got = con.features()
    w %= 120  # the clip loops every 120 windows (1200 frames)
    if w not in expected_features:
        pytest.skip(f"window {w} not in expected_features.csv (kws.ref_features --windows)")
    ref = expected_features[w]
    assert len(got) == len(ref)
    diff = max(abs(a - b) for a, b in zip(got, ref))
    con.note(f"features w={w} max_abs_diff={diff}")
    assert diff <= FEATURE_TOL, f"window {w}: max |device - host| = {diff}"


@pytest.mark.parametrize("delay_ms", [50, 120, 250])
def test_slow_consumer(ctx, boot, delay_ms):
    """`kws inject <ms>` for a while, then 0: drops/skips follow the policy and the backlog drains."""
    hold = 30.0 if not ctx.qemu else 5.0
    con = boot()
    con.banner()
    con.read_until(lambda l: "KWS R w=2 " in l, timeout=60)
    lines = con.collect(2.0)
    inf_us = timing(lines)["inf_p50_us"] or 0
    con.command(f"kws inject {delay_ms}")
    con.collect(hold)
    loaded = con.stats()
    con.command("kws inject 0")
    # recovered: backlog at most one stride and no new misses between two S lines
    recovered, prev = None, loaded
    for _ in range(60):
        line = con.read_until(lambda l: S_RE.search(l) is not None, timeout=30)[-1]
        s = kv(S_RE.search(line).group(1))
        if s["lvl"] <= STRIDE and s["miss"] == prev["miss"] and s["drop"] == prev["drop"]:
            recovered = s
            break
        prev = s
    assert recovered is not None, f"no recovery after inject 0 (last S {prev})"
    con.note(f"inject {delay_ms}: inf_p50 {inf_us} us loaded {loaded} recovered {recovered}")
    overloaded = inf_us + delay_ms * 1000 > STRIDE * 10_000
    for s in (loaded, recovered):
        assert not invariants(s), invariants(s)
    if overloaded:
        assert loaded["skip"] + loaded["drop"] > 0, f"overloaded but nothing skipped or dropped: {loaded}"
    else:
        assert loaded["drop"] == 0, f"not overloaded ({inf_us} us + {delay_ms} ms) but frames dropped: {loaded}"
