"""stage_breakdown on parsed KWS S and R lines."""

from __future__ import annotations

import pytest

from kwshost.results import parse_line
from kwshost.stages import format_breakdown, stage_breakdown

# Firmware order (app/src/report.c). A None value omits that field.
_S_ORDER = (
    "rx", "proc", "drop", "lvl", "lost", "hwm", "run", "skip", "miss",
    "ram_arena", "stack_min", "rx_bad", "rx_ovr", "old", "rst", "rep_lost",
    "dfirst", "dlast", "t_up", "t_busy", "t_fe", "t_inf", "t_rep",
)


def _s(**over) -> dict:
    fields = {
        "rx": 1000, "proc": 1000, "drop": 0, "lvl": 0, "lost": 0, "hwm": 2,
        "run": 10, "skip": 0, "miss": 0, "ram_arena": 24000, "stack_min": 512,
        "rx_bad": 0, "rx_ovr": 0, "old": 0, "rst": 0, "rep_lost": 0,
        "dfirst": 0, "dlast": 0, "t_up": 1_000_000, "t_busy": 400_000,
        "t_fe": 100_000, "t_inf": 200_000, "t_rep": 50_000,
    }
    fields.update(over)
    body = " ".join(f"{key}={fields[key]}" for key in _S_ORDER if fields[key] is not None)
    typ, rec = parse_line(f"KWS S {body}")
    assert typ == "S"
    return rec


def _r(inf_us: int, w: int) -> dict:
    line = (
        f"KWS R w={w} seq={10 * w + 99} top=0 lbl=silence score=0 "
        f"t_last=1 t_res=2 inf_us={inf_us} gap=0 miss=0"
    )
    typ, rec = parse_line(line)
    assert typ == "R"
    return rec


def _later(**over) -> dict:
    """A snapshot after the _s() defaults: every stage field and run moved forward."""
    fields = {
        "run": 60, "t_up": 3_000_000, "t_busy": 1_400_000,
        "t_fe": 350_000, "t_inf": 700_000, "t_rep": 200_000, "rep_lost": 4,
    }
    fields.update(over)
    return _s(**fields)


def test_breakdown_normal():
    s0 = _s(rep_lost=1)
    s1 = _later()
    rs = [_r(10, 0), _r(20, 1), _r(30, 2)]
    b = stage_breakdown(s0, s1, rs)

    windows = 60 - 10
    up = 3_000_000 - 1_000_000
    busy = 1_400_000 - 400_000
    fe = 350_000 - 100_000
    inf = 700_000 - 200_000
    rep = 200_000 - 50_000
    rest = busy - fe - inf - rep
    assert b == {
        "windows": windows,
        "up_us": up,
        "busy_us": busy,
        "fe_us": fe,
        "inf_us": inf,
        "rep_us": rep,
        "rest_us": rest,
        "idle_us": up - busy,
        "busy_share": busy / up,
        "per_window_us": {
            "fe": fe / windows,
            "inf": inf / windows,
            "rep": rep / windows,
            "rest": rest / windows,
        },
        "inf_us_sum": 10 + 20 + 30,
        "r_count": 3,
        "rep_lost": 4 - 1,
    }
    assert windows == 50 and rest == 100_000 and busy / up == 0.5


def test_breakdown_zero_windows():
    s0 = _s(run=4, t_up=1000, t_busy=400, t_fe=100, t_inf=200, t_rep=50, rep_lost=0)
    s1 = _s(run=4, t_up=1800, t_busy=700, t_fe=160, t_inf=300, t_rep=90, rep_lost=0)
    b = stage_breakdown(s0, s1, [])
    up = 1800 - 1000
    busy = 700 - 400
    fe = 160 - 100
    inf = 300 - 200
    rep = 90 - 50
    rest = busy - fe - inf - rep
    assert b == {
        "windows": 0,
        "up_us": up,
        "busy_us": busy,
        "fe_us": fe,
        "inf_us": inf,
        "rep_us": rep,
        "rest_us": rest,
        "idle_us": up - busy,
        "busy_share": busy / up,
        "per_window_us": {"fe": 0.0, "inf": 0.0, "rep": 0.0, "rest": 0.0},
        "inf_us_sum": 0,
        "r_count": 0,
        "rep_lost": 0,
    }


def test_missing_stage_field():
    s0 = _s()
    s1 = _later(t_fe=None)
    with pytest.raises(ValueError, match="t_fe"):
        stage_breakdown(s0, s1, [])


@pytest.mark.parametrize(
    ("which", "field"),
    [
        ("s0", "t_fe"),
        ("s1", "t_fe"),
        ("s0", "run"),
        ("s1", "run"),
    ],
)
def test_missing_field_names_the_snapshot_and_the_field(which, field):
    s0 = _s()
    s1 = _later()
    del (s0 if which == "s0" else s1)[field]
    with pytest.raises(ValueError, match=rf"{which} missing.*{field}"):
        stage_breakdown(s0, s1, [])


@pytest.mark.parametrize("field", ["t_up", "t_busy", "t_fe", "t_inf", "t_rep", "run"])
def test_decreased_field_raises(field):
    s0 = _s()
    s1 = _later(**{field: s0[field] - 1})
    with pytest.raises(ValueError, match=f"{field} decreased"):
        stage_breakdown(s0, s1, [])


def test_equal_t_up_is_not_later():
    s0 = _s()
    s1 = _later(t_up=s0["t_up"])
    with pytest.raises(ValueError, match="not later"):
        stage_breakdown(s0, s1, [])


def test_rep_lost_present_and_absent():
    both = stage_breakdown(_s(rep_lost=2), _later(rep_lost=5), [])
    assert both["rep_lost"] == 3

    absent = stage_breakdown(_s(rep_lost=None), _later(rep_lost=None), [])
    assert absent["rep_lost"] == 0
    assert "rep_lost" not in _s(rep_lost=None)

    only_s1 = stage_breakdown(_s(rep_lost=None), _later(rep_lost=4), [])
    assert only_s1["rep_lost"] == 4

    only_s0 = stage_breakdown(_s(rep_lost=4), _later(rep_lost=None), [])
    assert only_s0["rep_lost"] == -4


def test_format_breakdown_has_windows_and_busy_share():
    b = stage_breakdown(_s(), _later(), [_r(10, 0)])
    text = format_breakdown(b)
    assert text == (
        "windows=50 busy=50.0% fe=5000.0us inf=10000.0us rep=3000.0us rest=2000.0us per window"
    )
    assert "windows=50" in text and "50.0%" in text
