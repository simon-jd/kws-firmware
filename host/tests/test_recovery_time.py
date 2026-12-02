"""Overload recovery from R lines, and reboot times from host-timed console lines.

Both are pure: no console and no board. The milestone tests only call them.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import checks  # noqa: E402
from kwshost import constants  # noqa: E402

_V = "KWS V fw=0.1.1 git=abcdef012345 slot=0 img=test clk=150000000 model=1a2b3c4d"
_U_RUN = "KWS U st=running checked=0 bad=0 act=none"
_U_PASS = "KWS U st=pass checked=30 bad=0 act=confirmed"


def _r(w, t_res, inf_us, lat, miss, t_last=None):
    if t_last is None:
        t_last = t_res - lat
    return {
        "w": w,
        "seq": 99 + w * 10,
        "top": 0,
        "lbl": "silence",
        "score": 0,
        "t_last": t_last,
        "t_res": t_res,
        "inf_us": inf_us,
        "gap": 0,
        "miss": miss,
    }


def test_r_baseline_is_the_nearest_rank_inf_p50():
    # nearest-rank p50 of six values is the third smallest, 10000.
    records = [
        _r(0, 1_000_000, 9000, 8000, 0),
        _r(1, 1_100_000, 10000, 9000, 0),
        _r(2, 1_200_000, 10000, 12000, 0),
        _r(3, 1_300_000, 10500, 7000, 0),
        _r(4, 1_400_000, 11000, 10000, 0),
        _r(5, 50, 10000, 0, 0, t_last=100),
    ]
    base = checks.r_baseline(records)
    assert base == checks.RecoveryBaseline(inf_p50_us=10000)
    assert checks.r_baseline([]) is None


def test_no_miss_means_at_most_one_stride_of_backlog():
    """miss=0: the result came within the deadline of its window's last frame (a miss is
    `t_result - t_last > deadline`, so exactly the deadline is not one). The deadline is
    one stride, so at most one stride of frames had queued behind that window: Task 11's
    "backlog <= 1 stride and no more misses" is "no more misses" on the R lines."""
    assert constants.DEADLINE_US == constants.STRIDE_FRAMES * 1_000_000 // constants.FRAMES_PER_S


def _run():
    """Normal, an injected stretch, a drain (latency rises then falls), then settled windows."""
    normal = [_r(w, 1_000_000 + w * 100_000, 10_000, 8_000, 0) for w in range(5)]
    injected = [
        _r(5, 1_500_000, 250_000, 200_000, 1),
        _r(6, 1_700_000, 250_000, 220_000, 1),
        _r(7, 1_900_000, 250_000, 240_000, 1),
    ]
    # inject 0 has been sent. One inference is still inside the injected delay.
    drain = [
        _r(8, 2_000_000, 200_000, 180_000, 1),
        _r(9, 2_200_000, 150_000, 240_000, 1),
        _r(10, 2_400_000, 10_000, 260_000, 1),  # inf_us back; latency still rising
        _r(11, 2_600_000, 10_000, 300_000, 1),  # peak
        _r(12, 2_800_000, 10_000, 80_000, 1),
        _r(13, 3_000_000, 10_000, 95_000, 0),  # within the deadline: no more misses from here
    ]
    return normal, injected, drain


def test_overload_recovery_names_effect_recovered_and_duration():
    normal, injected, drain = _run()
    # Latency keeps falling towards the pre-inject 8 ms; that is not part of the measurement.
    good = [_r(14 + i, 3_200_000 + i * 100_000, 10_000, 8_000 + 5_000 * (9 - i), 0) for i in range(10)]
    records = normal + injected + drain + good
    baseline = checks.RecoveryBaseline(inf_p50_us=10_000)
    found = checks.overload_recovery(records, len(normal) + len(injected), baseline)
    assert found is not None
    assert found.t_effect == 2_400_000
    assert found.t_recovered == 3_000_000
    assert found.recovery_ms == 600.0


def test_overload_recovery_stops_at_the_last_miss_not_at_the_old_latency():
    """A QEMU log of test_slow_consumer at inject 250 ms: inf_us back at w=452, the last miss at
    w=457. From w=458 on no window misses (latency 96 ms, falling to the pre-inject 73 ms by
    w=462). Task 11's end point is w=458: 46,932,069 - 46,511,667 us = 420.402 ms."""
    lat = {452: 275_656, 453: 240_000, 454: 205_000, 455: 170_000, 456: 135_000, 457: 102_003,
           458: 96_058, 459: 90_000, 460: 84_000, 461: 78_000, 462: 73_399}
    t0 = 46_511_667
    t_res = {w: t0 + (w - 452) * 65_270 for w in lat}
    t_res[457], t_res[458], t_res[462] = 46_838_014, 46_932_069, 47_309_410
    records = [_r(w, t_res[w], 67_650, lat[w], int(lat[w] > constants.DEADLINE_US)) for w in sorted(lat)]
    records += [_r(463 + i, 47_309_410 + (i + 1) * 100_000, 67_640, 73_000, 0) for i in range(10)]
    found = checks.overload_recovery(records, 0, checks.RecoveryBaseline(inf_p50_us=67_638))
    assert found is not None
    assert (found.t_effect, found.t_recovered) == (46_511_667, 46_932_069)
    assert found.recovery_ms == 420.402


def test_overload_recovery_in_the_first_window():
    """inf_us is already back, and that same window starts the settled run."""
    normal, injected, _drain = _run()
    first = 5_000_000
    good = [_r(20 + i, first + i * 100_000, 10_000, 8_000, 0) for i in range(10)]
    records = normal + injected + good
    baseline = checks.RecoveryBaseline(inf_p50_us=10_000)
    found = checks.overload_recovery(records, len(normal) + len(injected), baseline)
    assert found is not None
    assert found.t_effect == first
    assert found.t_recovered == first
    assert found.recovery_ms == 0.0


def test_overload_recovery_never_settles_fails_with_the_last_r_records():
    normal, injected, drain = _run()
    # Nine windows without a miss (w=13 and eight more) is not the run of ten. inf_us did come back.
    short = [_r(14 + i, 3_200_000 + i * 100_000, 10_000, 8_000, 0) for i in range(8)]
    records = normal + injected + drain + short
    baseline = checks.RecoveryBaseline(inf_p50_us=10_000)
    found = checks.overload_recovery(records, len(normal) + len(injected), baseline)
    message = checks.recovery_failure(records)
    assert found is None, message
    for rec in records[-3:]:
        assert f"w={rec['w']}" in message
        assert f"inf_us={rec['inf_us']}" in message
        assert f"miss={rec['miss']}" in message
        assert f"t_res={rec['t_res']}" in message

    # inf_us never returns to the baseline: also no recovery.
    stuck = normal + injected + [_r(8 + i, 2_000_000 + i * 100_000, 250_000, 200_000, 1) for i in range(12)]
    assert checks.overload_recovery(stuck, len(normal), baseline) is None


def test_overload_recovery_duration_wraps_like_a_u32():
    t_effect = 0xFFFFF000
    t_recovered = (t_effect + 8000) & 0xFFFFFFFF
    assert t_recovered < t_effect
    records = [_r(0, t_effect, 5_000, 50_000, 1)]
    records += [
        _r(1 + i, (t_recovered + i * 1000) & 0xFFFFFFFF, 5_000, 8_000, 0)
        for i in range(10)
    ]
    # The settled windows' t_last sits above t_res: the subtraction has to wrap too.
    for rec in records[1:]:
        rec["t_last"] = (rec["t_res"] - 8_000) & 0xFFFFFFFF
    baseline = checks.RecoveryBaseline(inf_p50_us=5_000)
    found = checks.overload_recovery(records, 0, baseline)
    assert found is not None
    assert found.t_effect == t_effect
    assert found.t_recovered == t_recovered
    assert found.recovery_ms == 8.0


def test_reboot_times_from_the_action_to_the_banner_and_the_verdict():
    t0 = 1_000.0
    timed = [
        (t0 - 1.0, _V),          # previous boot
        (t0 - 0.5, _U_PASS),
        (t0, _V),                # exactly the action: not this boot
        (t0 + 0.25, "boot noise"),
        (t0 + 0.5, _V),
        (t0 + 1.0, _U_RUN),      # not a verdict
        (t0 + 2.5, _U_PASS),
        (t0 + 3.0, _V),          # a later banner does not move the first one
    ]
    got = checks.reboot_times(t0, timed)
    assert got == checks.RebootTimes(banner_s=0.5, verdict_s=2.5)


def test_reboot_times_missing_verdict_is_none():
    t0 = 1_000.0
    banner_only = [(t0 + 0.5, _V), (t0 + 1.0, _U_RUN)]
    assert checks.reboot_times(t0, banner_only) is None
    verdict_only = [(t0 + 2.5, _U_PASS)]
    assert checks.reboot_times(t0, verdict_only) is None
    assert checks.reboot_times(t0, []) is None


def test_reboot_times_after_a_request_are_upper_bounds():
    t0 = 1_000.0
    timed = [(t0 + 6.0, _V), (t0 + 9.0, _U_PASS)]
    plain = checks.reboot_times(t0, timed)
    assert (plain.banner_requested, plain.verdict_requested) == (False, False)
    # The console was reopened after the reset: no banner within 5 s, so `kws version` was sent.
    asked = checks.reboot_times(t0, timed, [(t0 + 5.5, "kws version")])
    assert (asked.banner_s, asked.verdict_s) == (6.0, 9.0)
    assert (asked.banner_requested, asked.verdict_requested) == (True, False)
    both = checks.reboot_times(t0, timed, [(t0 + 5.5, "kws version"), (t0 + 8.0, "kws selftest")])
    assert (both.banner_requested, both.verdict_requested) == (True, True)
    # Requests before the action, after the line, or other commands do not mark it.
    others = [(t0 - 1.0, "kws version"), (t0 + 7.0, "kws version"), (t0 + 9.5, "kws selftest"), (t0 + 2.0, "kws stats")]
    late = checks.reboot_times(t0, timed, others)
    assert (late.banner_requested, late.verdict_requested) == (False, False)


def test_overload_recovery_thresholds_are_inclusive_and_exact():
    """inf_us is back at p50 + 20 % (12,000 of 10,000), not above. One miss among the ten windows
    after a candidate moves the end past that miss."""
    baseline = checks.RecoveryBaseline(inf_p50_us=10_000)
    records = [
        _r(0, 1_000_000, 12_001, 4_000, 0),  # inf_us one over the limit: not the effect
        _r(1, 1_100_000, 12_000, 7_000, 0),  # the effect
        *[_r(2 + i, 1_200_000 + i * 100_000, 10_000, 7_000, 0) for i in range(8)],
        _r(10, 2_000_000, 10_000, 100_001, 1),  # the tenth window from w=1 misses
        *[_r(11 + i, 2_100_000 + i * 100_000, 10_000, 7_000, 0) for i in range(10)],
    ]
    found = checks.overload_recovery(records, 0, baseline)
    assert found is not None
    assert (found.t_effect, found.t_recovered, found.recovery_ms) == (1_100_000, 2_100_000, 1000.0)
    # Without that miss the effect window itself starts the ten.
    records[10] = _r(10, 2_000_000, 10_000, 100_000, 0)
    found = checks.overload_recovery(records, 0, baseline)
    assert (found.t_effect, found.t_recovered, found.recovery_ms) == (1_100_000, 1_100_000, 0.0)


def test_reboot_times_from_a_reset_call_are_upper_bounds_with_the_call_time():
    """The probe reset runs pyocd: the reset happens somewhere inside that call, so times from the
    call's start are upper bounds, and the call's own length is kept (subtract it for a lower bound)."""
    t0 = 1_000.0
    timed = [(t0 + 0.4, "pyocd still connecting"), (t0 + 2.0, _V), (t0 + 3.5, _U_PASS)]
    got = checks.reboot_times(t0, timed, action_done=t0 + 1.25)
    assert (got.banner_s, got.verdict_s, got.action_s) == (2.0, 3.5, 1.25)
    assert checks.reboot_note("reset", got) == "reboot reset: banner_s<=2.000 verdict_s<=3.500 reset_call_s=1.250"
    plain = checks.reboot_times(t0, timed)
    assert plain.action_s is None
    assert checks.reboot_note("smp-upgrade", plain) == "reboot smp-upgrade: banner_s=2.000 verdict_s=3.500"
    asked = checks.reboot_times(t0, timed, [(t0 + 1.5, "kws version")])
    assert checks.reboot_note("fault", asked) == "reboot fault: banner_s<=2.000 verdict_s=3.500"
