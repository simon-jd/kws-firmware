"""Sequence and accounting checks over device output."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SeqReport:
    count: int = 0
    gaps: int = 0  # forward jumps
    lost: int = 0  # seqs in [first, last] never seen
    dups: int = 0
    reorder: int = 0  # seen after a later seq (and not a duplicate)
    first: int | None = None
    last: int | None = None


def _unwrap(seqs):
    """Map u32 seqs onto a monotonic 64-bit line (wrap-safe, assumes jumps < 2^31)."""
    out, prev, base = [], None, 0
    for s in seqs:
        s &= 0xFFFFFFFF
        if prev is not None:
            d = (s - prev) & 0xFFFFFFFF
            if d >= 1 << 31:
                d -= 1 << 32
            base += d
        else:
            base = s
        out.append(base)
        prev = s
    return out


def check_sequence(seqs) -> SeqReport:
    seqs = list(seqs)
    r = SeqReport(count=len(seqs))
    if not seqs:
        return r
    u = _unwrap(seqs)
    seen, hi = set(), None
    for x in u:
        if x in seen:
            r.dups += 1
            continue
        if hi is not None:
            if x < hi:
                r.reorder += 1
            elif x > hi + 1:
                r.gaps += 1
        seen.add(x)
        hi = x if hi is None else max(hi, x)
    lo = min(seen)
    r.lost = (hi - lo + 1) - len(seen)
    r.first, r.last = seqs[0], seqs[-1]
    return r


@dataclass
class WindowReport:
    windows: int = 0
    # Host's view of windows that printed nothing between consecutive R lines of one segment.
    # A backward seq step (see restarts) starts a segment. The phase is the unwrapped seq of
    # that segment's first non-gap window. k(x) = floor((x - phase) / stride) on the unwrapped
    # seq, and each step adds max(k(seq) - k(prev) - 1, 0). Gap windows before the first
    # non-gap window add nothing. This does not have to equal the device's skip, which also
    # counts warm-up and backlog skips differently.
    skipped: int = 0
    gap_windows: int = 0
    misaligned: int = 0  # non-gap window whose seq is off its segment's phase
    restarts: int = 0  # backward seq steps; each starts a new segment


def check_windows(rs, stride: int) -> WindowReport:
    r = WindowReport(windows=len(rs))
    if not rs:
        return r
    # Same mod-2^32 step as _unwrap. A negative step is a restart and starts a new segment.
    unwrapped = _unwrap(x["seq"] for x in rs)
    prev_u = None
    phase = None
    prev_k = None
    for x, u in zip(rs, unwrapped):
        if prev_u is not None and u < prev_u:
            r.restarts += 1
            phase = None
            prev_k = None
        gap = bool(x.get("gap"))
        if gap:
            r.gap_windows += 1
        if phase is None:
            if not gap:
                phase = u
                prev_k = 0
        else:
            delta = u - phase
            k = delta // stride
            if not gap and delta % stride:
                r.misaligned += 1
            r.skipped += max(k - prev_k - 1, 0)
            prev_k = k
        prev_u = u
    return r


def check_accounting(s: dict, path: str = "timer", sent: int | None = None) -> list:
    """Errors in one KWS S line. path is "timer" or "stream".

    Both paths require rx == proc + drop + lvl. When sent is given, rx > sent is an error.
    Transport loss (sent - rx) is not an error here; report it separately.

    On the timer path every offered frame has the next seq and frames keep coming, so once
    the ring has drained (lvl == 0) the consumer has seen the frame after every hole.
    lost < drop is then an error.

    On the stream path the host decides what comes next. Drops just before the host stops
    have no later frame of the same stream to reveal the hole, and drops just before a
    restart vanish because a restart counts no missing frames. lost < drop at lvl == 0 is
    correct there, and this path does not apply that rule.
    """
    # dfirst/dlast are not checked here. On the stream path a restart between two drops makes the
    # range span two streams, so dlast - dfirst means nothing there.
    if path not in ("timer", "stream"):
        raise ValueError(f"unknown path {path!r}")
    errs = []
    if s["rx"] != s["proc"] + s["drop"] + s.get("lvl", 0):
        errs.append(f"rx {s['rx']} != proc {s['proc']} + drop {s['drop']} + lvl {s.get('lvl', 0)}")
    # While lvl > 0 the frame after a hole may still be queued. A drained timer ring has seen it.
    # A stream drop at the end of a session, or just before a restart, never gets that frame.
    if path == "timer" and s.get("lvl", 0) == 0 and s.get("lost", s["drop"]) < s["drop"]:
        errs.append(f"lost {s['lost']} < drop {s['drop']}: ring drops must show up as sequence holes")
    if sent is not None and s["rx"] > sent:
        errs.append(f"device rx {s['rx']} > host sent {sent}")
    return errs
