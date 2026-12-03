"""CPU busy time and per-stage timing between two KWS S snapshots.

The five fields are cumulative microseconds from the last `kws reset` (or boot)
to the consumer's snapshot:

t_up    wall time, from the 64-bit cycle counter
t_busy  CPU time of every thread except idle. The kernel samples thread usage
        at context switches, so an interrupt is counted with the thread it
        interrupted: busy when that is not the idle thread, idle when it is.
t_fe    front end: feature pushes and build_input, in the consumer
t_inf   kws_infer_run, plus the error print when it fails (not the
        `kws inject` sleep)
t_rep   report-thread execution time inside its print routine

t_fe, t_inf and t_rep do not overlap, so
t_fe + t_inf + t_rep <= t_busy <= t_up. t_busy - t_fe - t_inf - t_rep is the
rest: the consumer outside those two stages (ring and sequence bookkeeping, run
decisions, the feature-dump copy, arg-max, posting results and stats, shell
requests), the other threads (shell, the stream thread while the consumer
waits, the report thread outside printing), the scheduler, and interrupts that
land in them.

t_fe and t_inf are wall time in the consumer, like inf_us. Preemption by
interrupts and the stream thread is inside them. busy_share is the idle-thread
view of CPU load: interrupts that arrive while the CPU idles count as idle.
"""

from __future__ import annotations

_FIELDS = ("t_up", "t_busy", "t_fe", "t_inf", "t_rep")
_PER_WINDOW = ("fe", "inf", "rep", "rest")


def stage_breakdown(s0: dict, s1: dict, r_between: list[dict]) -> dict:
    """Deltas from snapshot `s0` to the later snapshot `s1`.

    `r_between` is the R records printed between those two S lines, in console
    order. Both snapshots are one boot: a stage field or `run` that goes
    backwards is a reset or a reboot in between. `t_up` must advance.
    """
    for label, snap in (("s0", s0), ("s1", s1)):
        missing = [name for name in _FIELDS if name not in snap]
        if missing:
            raise ValueError(f"{label} missing stage field(s) {', '.join(missing)}")
        if "run" not in snap:
            raise ValueError(f"{label} missing run")
    for name in (*_FIELDS, "run"):
        if s1[name] < s0[name]:
            raise ValueError(f"{name} decreased from {s0[name]} to {s1[name]}")
    if s1["t_up"] <= s0["t_up"]:
        raise ValueError(f"s1 is not later: t_up {s1['t_up']} is not larger than {s0['t_up']}")

    windows = s1["run"] - s0["run"]
    up_us = s1["t_up"] - s0["t_up"]
    busy_us = s1["t_busy"] - s0["t_busy"]
    fe_us = s1["t_fe"] - s0["t_fe"]
    inf_us = s1["t_inf"] - s0["t_inf"]
    rep_us = s1["t_rep"] - s0["t_rep"]
    rest_us = busy_us - fe_us - inf_us - rep_us
    parts = {"fe": fe_us, "inf": inf_us, "rep": rep_us, "rest": rest_us}
    if windows == 0:
        per_window = {name: 0.0 for name in _PER_WINDOW}
    else:
        per_window = {name: parts[name] / windows for name in _PER_WINDOW}
    return {
        "windows": windows,
        "up_us": up_us,
        "busy_us": busy_us,
        "fe_us": fe_us,
        "inf_us": inf_us,
        "rep_us": rep_us,
        "rest_us": rest_us,
        "idle_us": up_us - busy_us,
        "busy_share": busy_us / up_us,
        "per_window_us": per_window,
        "inf_us_sum": sum(r["inf_us"] for r in r_between),
        "r_count": len(r_between),
        "rep_lost": s1.get("rep_lost", 0) - s0.get("rep_lost", 0),
    }


def format_breakdown(b: dict) -> str:
    """One console note: window count, busy share, and per-window stage times."""
    pw = b["per_window_us"]
    return (
        f"windows={b['windows']} busy={100 * b['busy_share']:.1f}% "
        f"fe={pw['fe']:.1f}us inf={pw['inf']:.1f}us "
        f"rep={pw['rep']:.1f}us rest={pw['rest']:.1f}us per window"
    )
