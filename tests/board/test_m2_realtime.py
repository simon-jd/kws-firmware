"""M2: real-time measurements on the fixed model, clip and clock (Task 11)."""
from __future__ import annotations

import time

import pytest
from checks import (
    STRIDE,
    invariants,
    invariants_all,
    labels,
    overload_recovery,
    r_baseline,
    recovered as backlog_drained,
    recovery_failure,
    settled_last,
    stack_errors,
    stack_usage,
    timing,
)
from kwsboard import record
from kwshost.constants import CLIP_WINDOWS, FE_COEFFS, FE_COLUMNS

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
    final = settled_last(con.lines)  # no drop since the S line before: the lower bound applies too
    assert not invariants(s, final=final), invariants(s, final=final)
    assert not invariants_all(con.lines), invariants_all(con.lines)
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
    w %= CLIP_WINDOWS  # the clip loops every 120 windows (1200 frames)
    if w not in expected_features:
        pytest.skip(f"window {w} not in expected_features.csv (kws.ref_features)")
    ref = expected_features[w]
    assert len(got) == len(ref)
    diff = max(abs(a - b) for a, b in zip(got, ref))
    con.note(f"features w={w} max_abs_diff={diff}")
    assert diff <= FEATURE_TOL, f"window {w}: max |device - host| = {diff}"


# 49 columns x 10 coefficients, the INT8 window `kws features` prints.
FEATURE_VALUES = FE_COLUMNS * FE_COEFFS
# A dump printed on the inference thread adds about 1.4 ms on the QEMU timer
# image (icount) and about 130 ms on the board at 115200 Bd. The ten windows
# before a dump span well under 0.2 ms on QEMU. 0.8 ms sits between that span
# and the dump, so this fails while the print still runs on the inference thread.
LAT_MARGIN_US = 800


def _r_of(line: str, note=None) -> dict | None:
    return record(line, "R", note)


def _lat_us(r: dict) -> int:
    """Last-frame-to-result time, t_res - t_last, in microseconds."""
    return int(r["t_res"]) - int(r["t_last"])


def _median(xs: list[int]) -> float:
    xs = sorted(xs)
    mid = len(xs) // 2
    if len(xs) % 2:
        return float(xs[mid])
    return (xs[mid - 1] + xs[mid]) / 2


def _f_dump(line: str, note=None) -> dict | None:
    """The F record on this line, or None when the line is not a feature dump.

    `tail` is whatever follows the values and `kws` counts KWS records from the
    dump onward, so a line with other KWS text in it still fails the check. Other
    KWS text inside the dump makes the line malformed for the parser; it is still
    returned (no values, the whole text as `tail`), so the check names it instead
    of waiting for a dump that will not come. A dump starts with `KWS F w=`; the
    command's own reply only names the line type.
    """
    start = line.find("KWS F w=")
    if start < 0:
        return None
    body = line[start:]
    rec = record(line, "F", note)
    if rec is None:
        return {"w": None, "vals": [], "tail": body.strip(), "kws": body.count("KWS"), "line": line}
    tokens = body.split()
    expect = ["KWS", "F", f"w={rec['w']}", *[str(v) for v in rec["vals"]]]
    tail = "" if tokens == expect else body.strip()
    return {
        "w": rec["w"],
        "vals": rec["vals"],
        "tail": tail,
        "kws": body.count("KWS"),
        "line": line,
    }


def test_features_dump_keeps_deadline(ctx, boot):
    """`kws features` prints the next window without pushing that window past its deadline.

    The F line names the window and comes out before that window's R line. Its 490
    values are the whole line: no other KWS text in the middle. The window's miss
    flag stays 0, and t_res - t_last stays within LAT_MARGIN_US of the median of
    the 10 windows before it. A second request afterwards dumps a later window.
    """
    con = boot()
    con.banner()
    con.read_until(lambda l: "KWS R w=20 " in l, timeout=90)
    con.command("kws features")
    end = time.monotonic() + 30
    dump = None
    result = None
    while time.monotonic() < end and (dump is None or result is None):
        line = con.readline(end - time.monotonic())
        if line is None:
            continue
        if dump is None:
            dump = _f_dump(line, con.note)
            continue
        rr = _r_of(line, con.note)
        if rr is not None and rr["w"] == dump["w"]:
            result = rr
    assert dump is not None, "no KWS F line after kws features"
    assert dump["kws"] == 1 and dump["tail"] == "", (
        f"KWS text interleaved in the F line: {dump['line'][:120]}"
    )
    assert len(dump["vals"]) == FEATURE_VALUES, f"{len(dump['vals'])} values, want {FEATURE_VALUES}"
    assert result is not None, f"no KWS R line for dumped window {dump['w']}"

    by_w = {}
    for line in con.lines:
        rr = _r_of(line)
        if rr is not None:
            by_w[rr["w"]] = rr
    w = dump["w"]
    missing = [k for k in range(w - 10, w) if k not in by_w]
    assert not missing, f"windows before {w} missing: {missing}"
    prev = [_lat_us(by_w[k]) for k in range(w - 10, w)]
    dumped = _lat_us(result)
    med = _median(prev)
    spread = max(prev) - min(prev)
    con.note(
        f"qemu={int(ctx.qemu)} dump w={w} n={len(dump['vals'])} miss={result['miss']} "
        f"lat={dumped} median10={med:.0f} spread={spread} delta={dumped - med:.0f}"
    )
    assert result["miss"] == 0, result
    assert abs(dumped - med) <= LAT_MARGIN_US, (
        f"w={w} lat={dumped} median10={med:.0f} spread={spread} "
        f"delta={dumped - med:.0f} margin={LAT_MARGIN_US} miss={result['miss']} prev={prev}"
    )

    # The dump buffer is free again once its line is out: a second request dumps a later window.
    con.command("kws features")
    end = time.monotonic() + 30
    again = None
    while time.monotonic() < end and again is None:
        line = con.readline(end - time.monotonic())
        if line is not None:
            again = _f_dump(line, con.note)
    assert again is not None, "no KWS F line after a second kws features"
    assert again["w"] > w, f"second dump w={again['w']}, first w={w}"
    assert len(again["vals"]) == FEATURE_VALUES, f"{len(again['vals'])} values, want {FEATURE_VALUES}"


def _overload_from(con, t_inject0, baseline):
    """R records in arrival order, and the index of the first one at or after `kws inject 0`."""
    assert len(con.times) == len(con.lines)
    records = []
    inject0_index = None
    for arrived, line in zip(con.times, con.lines):
        rec = _r_of(line)
        if rec is None:
            continue
        if inject0_index is None and arrived >= t_inject0:
            inject0_index = len(records)
        records.append(rec)
    if inject0_index is None:
        inject0_index = len(records)
    return overload_recovery(records, inject0_index, baseline), records


@pytest.mark.parametrize("delay_ms", [50, 120, 250])
def test_slow_consumer(ctx, boot, delay_ms):
    """`kws inject <ms>` for a while, then 0: drops/skips follow the policy and the backlog drains.

    The recovery time is a measurement, noted for docs/results/m2.md. No numeric bound.
    Two intervals, defined in plan Task 11: recovery_ms in device time (checks.overload_recovery)
    and host_recovery_s on the host clock (inject 0 sent -> the S line accepted as recovered).
    """
    hold = 30.0 if not ctx.qemu else 5.0
    con = boot()
    con.banner()
    con.read_until(lambda l: "KWS R w=2 " in l, timeout=60)
    lines = con.collect(2.0)
    inf_us = timing(lines)["inf_p50_us"] or 0
    baseline = r_baseline([r for line in lines if (r := _r_of(line)) is not None])
    con.command(f"kws inject {delay_ms}")
    con.collect(hold)
    loaded = con.stats()
    t_inject0 = time.time()
    con.command("kws inject 0")
    # recovered: backlog at most one stride, no new miss or drop since the S line before, frames received
    recovered, prev = None, loaded
    recovered_at = None
    for _ in range(60):
        line = con.read_until(lambda l: _s_of(l, con.note) is not None, timeout=30)[-1]
        s = _s_of(line)
        if backlog_drained(prev, s):
            recovered = s
            recovered_at = con.times[-1]
            break
        prev = s
    assert recovered is not None, f"no recovery after inject 0 (last S {prev})"
    con.note(f"inject {delay_ms}: inf_p50 {inf_us} us loaded {loaded} recovered {recovered}")
    overloaded = inf_us + delay_ms * 1000 > STRIDE * 10_000
    assert not invariants(loaded), invariants(loaded)  # still overloaded: per-line rules only
    # settled (see checks.recovered): with the ring drained every drop is a counted hole
    assert not invariants(recovered, final=True), invariants(recovered, final=True)
    assert not invariants_all(con.lines), invariants_all(con.lines)
    if overloaded:
        assert loaded["skip"] + loaded["drop"] > 0, f"overloaded but nothing skipped or dropped: {loaded}"
    else:
        assert loaded["drop"] == 0, f"not overloaded ({inf_us} us + {delay_ms} ms) but frames dropped: {loaded}"

    # Device time needs ten windows without a miss after inf_us is back. The S line
    # can arrive before the tenth of them, so keep reading until those windows are in
    # the log. host_recovery_s stops at the S line accepted above.
    found, records = _overload_from(con, t_inject0, baseline)
    if found is None and baseline is not None:
        end = time.monotonic() + 30
        while found is None and time.monotonic() < end:
            if con.readline(max(0.01, end - time.monotonic())) is None:
                continue
            found, records = _overload_from(con, t_inject0, baseline)
    assert found is not None, recovery_failure(records)
    host_recovery_s = recovered_at - t_inject0
    con.note(f"recovery_ms={found.recovery_ms:.3f} host_recovery_s={host_recovery_s:.3f}")


def _s_of(line: str, note=None) -> dict | None:
    return record(line, "S", note)


def _inf_us(line: str) -> int | None:
    rec = record(line, "R")
    return None if rec is None else rec["inf_us"]


# Periodic S lines follow a result whose win_run is a multiple of CONFIG_KWS_STATS_EVERY.
STATS_EVERY = 10


def _backed_up(line: str, note=None) -> bool:
    s = _s_of(line, note)
    return s is not None and s["drop"] > 150 and s["lvl"] > STRIDE


def _is_requested(s: dict, seen_runs: set[int]) -> bool:
    """True when `s` is not the periodic post for its run.

    A periodic S line is posted once, and only when `run` is a multiple of STATS_EVERY. The
    host timer can cover several of those intervals inside a couple of seconds, so arrival
    time alone does not separate a reply from the next periodic line. A second line for a run
    that already posted, or any line whose run is off that grid, was requested.
    """
    if s["run"] % STATS_EVERY != 0 or s["run"] in seen_runs:
        return True
    seen_runs.add(s["run"])
    return False


def _next_s(con, deadline: float) -> dict | None:
    left = deadline - time.monotonic()
    if left <= 0:
        return None
    try:
        line = con.read_until(lambda l: _s_of(l, con.note) is not None, timeout=left)[-1]
    except TimeoutError:
        return None
    return _s_of(line)


def test_stats_and_reset_under_overload(boot):
    """`kws stats` and `kws reset` take effect while `kws inject 250` keeps the ring full.

    Console.stats() returns the first S line after the command, periodic or requested. See
    `_is_requested` for how a reply is told apart from those periodic lines. The reply has to
    arrive within 2 s, while the ring is still above one stride.
    """
    con = boot()
    con.banner()
    con.read_until(lambda l: "KWS R w=2 " in l, timeout=60)
    lines = con.collect(2.0)
    inf_us = timing(lines)["inf_p50_us"] or 0
    delay_ms = 250
    overloaded = inf_us + delay_ms * 1000 > STRIDE * 10_000
    assert overloaded, f"inject {delay_ms} ms is not an overload at inf_p50 {inf_us} us"
    con.command(f"kws inject {delay_ms}")
    built = con.collect(3.0)  # let the ring fill and stay full
    got = con.read_until(lambda l: _backed_up(l, con.note), timeout=30)
    sync = _s_of(got[-1])
    assert sync["run"] % STATS_EVERY == 0, f"sync line is not periodic: {sync}"
    slept = [n for n in (_inf_us(l) for l in built + got) if n is not None]
    assert slept and slept[-1] >= delay_ms * 1000, f"inject sleep not in inf_us (last {slept[-1:]})"
    seen_runs = {
        s["run"]
        for line in got
        if (s := _s_of(line)) is not None and s["run"] % STATS_EVERY == 0
    }
    con.note(
        f"overload sync run={sync['run']} rx={sync['rx']} drop={sync['drop']} "
        f"lvl={sync['lvl']} inf_us={slept[-1]}"
    )

    t0 = time.monotonic()
    con.command("kws stats")
    reply = None
    deadline = t0 + 2.0
    while (s := _next_s(con, deadline)) is not None:
        if _is_requested(s, seen_runs):
            reply = s
            break
    dt = time.monotonic() - t0
    assert reply is not None, (
        f"kws stats was not answered within 2s under overload "
        f"(periodic runs {sorted(seen_runs)}, sync drop={sync['drop']} lvl={sync['lvl']})"
    )
    assert dt < 2.0, f"kws stats took {dt:.3f}s"
    assert reply["lvl"] > STRIDE, f"stats arrived after the ring drained: {reply}"
    con.note(
        f"stats reply in {dt:.3f}s run={reply['run']} rx={reply['rx']} drop={reply['drop']} "
        f"lost={reply['lost']} lvl={reply['lvl']}"
    )

    before = reply
    assert before["rx"] > 300, before
    assert before["drop"] > 150, before
    assert before["run"] >= STATS_EVERY, before
    t1 = time.monotonic()
    con.command("kws reset")
    con.command("kws stats")
    restarted = None
    seen: list[dict] = []
    deadline = t1 + 2.0
    while time.monotonic() < deadline:
        left = deadline - time.monotonic()
        try:
            line = con.read_until(lambda l: _s_of(l, con.note) is not None, timeout=left)[-1]
        except TimeoutError:
            break
        s = _s_of(line)
        seen.append(s)
        # Pre-reset counters keep growing. A line from after the reset has a much smaller rx
        # and counts only drops since the reset.
        if (
            s["rx"] * 4 < before["rx"]
            and s["run"] < before["run"]
            and s["drop"] * 2 < before["drop"]
        ):
            restarted = s
            break
    assert restarted is not None, (
        f"kws reset did not restart counters within 2s "
        f"(before rx={before['rx']} drop={before['drop']} run={before['run']}; saw {seen})"
    )
    con.note(
        f"reset visible in {time.monotonic() - t1:.3f}s rx {before['rx']}->{restarted['rx']} "
        f"drop {before['drop']}->{restarted['drop']} lost {before['lost']}->{restarted['lost']} "
        f"run {before['run']}->{restarted['run']}"
    )
    assert not invariants(restarted), invariants(restarted)

    con.command("kws inject 0")
    recovered, prev = None, restarted
    for _ in range(60):
        line = con.read_until(lambda l: _s_of(l, con.note) is not None, timeout=30)[-1]
        s = _s_of(line)
        if backlog_drained(prev, s):
            recovered = s
            break
        prev = s
    assert recovered is not None, f"no recovery after inject 0 (last S {prev})"
    con.note(
        f"recovered lost={recovered['lost']} drop={recovered['drop']} "
        f"rx={recovered['rx']} lvl={recovered['lvl']}"
    )
    assert not invariants(recovered, final=True), invariants(recovered, final=True)
    assert recovered["lost"] == recovered["drop"], recovered


def _check_dropped_seq(s, *, bound_by_rx, pre_dlast=None):
    """dfirst/dlast on one S line.

    `bound_by_rx` holds only before the first reset on the timer path: seq counts every offered
    frame from 0, so the newest dropped seq is below rx. After `kws reset` rx starts again and
    seq does not, and a drop's seq is above the pre-reset dlast (`pre_dlast`).
    """
    assert "dfirst" in s and "dlast" in s, f"S line has no dfirst/dlast: {s}"
    if s["drop"] == 0:
        assert s["dfirst"] == 0 and s["dlast"] == 0, s
    else:
        assert s["dfirst"] <= s["dlast"], s
        assert s["dlast"] - s["dfirst"] + 1 >= s["drop"], s
        if pre_dlast is not None:
            assert s["dfirst"] > pre_dlast, s
    if bound_by_rx:
        assert s["dlast"] < s["rx"], s


def test_dropped_seq_range(boot):
    """The S line reports the ring's first and newest dropped seq (`dfirst`, `dlast`).

    Both are 0 when `drop` is 0 (the value `kws reset` stores). On the timer path, before any
    reset, every dropped frame has its own seq and the newest of them is below `rx`.
    """
    con = boot()
    con.banner()
    con.read_until(lambda l: "KWS R w=2 " in l, timeout=60)
    con.command("kws inject 250")
    got = con.read_until(lambda l: _backed_up(l, con.note), timeout=40)
    sync = _s_of(got[-1])
    assert sync["run"] % STATS_EVERY == 0, f"sync line is not periodic: {sync}"
    seen_runs = {
        s["run"]
        for line in got
        if (s := _s_of(line)) is not None and s["run"] % STATS_EVERY == 0
    }

    t0 = time.monotonic()
    con.command("kws stats")
    reply = None
    deadline = t0 + 2.0
    while (s := _next_s(con, deadline)) is not None:
        if _is_requested(s, seen_runs):
            reply = s
            break
    assert reply is not None, (
        f"kws stats was not answered within 2s under overload "
        f"(periodic runs {sorted(seen_runs)}, sync drop={sync['drop']} lvl={sync['lvl']})"
    )
    assert reply["drop"] > 0 and reply["lvl"] > STRIDE, reply
    _check_dropped_seq(reply, bound_by_rx=True)
    con.note(
        f"before reset drop={reply['drop']} dfirst={reply['dfirst']} "
        f"dlast={reply['dlast']} rx={reply['rx']}"
    )

    before = reply
    t1 = time.monotonic()
    con.command("kws reset")
    con.command("kws stats")
    restarted = None
    seen: list[dict] = []
    deadline = t1 + 2.0
    while time.monotonic() < deadline:
        left = deadline - time.monotonic()
        try:
            line = con.read_until(lambda l: _s_of(l, con.note) is not None, timeout=left)[-1]
        except TimeoutError:
            break
        s = _s_of(line)
        seen.append(s)
        # Pre-reset counters keep growing. A line from after the reset has a much smaller rx
        # and counts only drops since the reset.
        if (
            s["rx"] * 4 < before["rx"]
            and s["run"] < before["run"]
            and s["drop"] * 2 < before["drop"]
        ):
            restarted = s
            break
    assert restarted is not None, (
        f"kws reset did not restart counters within 2s "
        f"(before rx={before['rx']} drop={before['drop']} run={before['run']}; saw {seen})"
    )
    _check_dropped_seq(restarted, bound_by_rx=False, pre_dlast=before["dlast"])
    con.note(
        f"after reset drop={restarted['drop']} dfirst={restarted['dfirst']} "
        f"dlast={restarted['dlast']} rx={restarted['rx']}"
    )

    con.command("kws inject 0")
    recovered, prev = None, restarted
    for _ in range(60):
        line = con.read_until(lambda l: _s_of(l, con.note) is not None, timeout=30)[-1]
        s = _s_of(line)
        if backlog_drained(prev, s):
            recovered = s
            break
        prev = s
    assert recovered is not None, f"no recovery after inject 0 (last S {prev})"
    _check_dropped_seq(recovered, bound_by_rx=False, pre_dlast=before["dlast"])
    con.note(
        f"recovered drop={recovered['drop']} dfirst={recovered['dfirst']} "
        f"dlast={recovered['dlast']} rx={recovered['rx']}"
    )


# The threads whose stacks the pipeline uses, and the interrupt stack (timer ISR, UART ISR).
PIPELINE_STACKS = ["kws_infer", "kws_report", "shell_uart", "IRQ 00"]


def test_peak_ram(ctx, boot):
    """Stack watermarks and the TFLM arena in use after one boot that ran every M2 load.

    In one boot: results, a `kws features` dump (printed by the report thread), `kws inject 250` (overload: ring
    drops, skipped windows, a waiting post), `kws inject 0` until the backlog drains, `kws stats`. Then the kernel
    shell's `kernel thread stacks` gives each thread's watermark (bytes never written since boot). No stack may
    have run out, and the inference thread's figure is at most the S line's stack_min read before it (a watermark
    only falls). Static RAM is the link map's (scripts/footprint.sh); the notes give the measured part of it.
    """
    con = boot()
    con.banner()
    con.read_until(lambda l: "KWS R w=20 " in l, timeout=90)
    w, vals = con.features()
    con.note(f"features w={w} n={len(vals)}")
    con.command("kws inject 250")
    con.collect(5.0 if not ctx.qemu else 3.0)
    loaded = con.stats()
    con.command("kws inject 0")
    recovered, prev = None, loaded
    for _ in range(60):
        line = con.read_until(lambda l: _s_of(l, con.note) is not None, timeout=30)[-1]
        s = _s_of(line)
        if backlog_drained(prev, s):
            recovered = s
            break
        prev = s
    assert recovered is not None, f"no recovery after inject 0 (last S {prev})"
    assert loaded["drop"] + loaded["skip"] > 0, f"inject 250 did not overload: {loaded}"
    last = con.stats()
    start = len(con.lines)
    con.command("kernel thread stacks")
    con.read_until(lambda l: "IRQ 00" in l and "real size" in l, timeout=10)
    con.collect(0.5)
    stacks = stack_usage(con.lines[start:])
    for name, st in sorted(stacks.items()):
        con.note(f"stack {name}: used {st['used']} of {st['size']} B (unused {st['unused']})")
    con.note(f"ram_arena {last['ram_arena']} stack_min {last['stack_min']} loaded {loaded} recovered {recovered}")
    assert not stack_errors(stacks, PIPELINE_STACKS), stack_errors(stacks, PIPELINE_STACKS)
    assert stacks["kws_infer"]["unused"] <= last["stack_min"], (stacks["kws_infer"], last)
    assert 0 < last["ram_arena"], last
