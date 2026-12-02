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
    skipped: int = 0  # missing windows between consecutive R lines
    gap_windows: int = 0
    misaligned: int = 0  # R seq step not a multiple of the stride


def check_windows(rs, stride: int) -> WindowReport:
    r = WindowReport(windows=len(rs))
    prev = None
    for x in rs:
        if x.get("gap"):
            r.gap_windows += 1
        if prev is not None:
            step = (x["seq"] - prev) & 0xFFFFFFFF
            if step % stride:
                r.misaligned += 1
            else:
                r.skipped += max(step // stride - 1, 0)
        prev = x["seq"]
    return r


def check_accounting(s: dict, sent: int | None = None) -> list:
    """Errors in one KWS S line. Transport loss (sent - rx) is not an error here; report it separately."""
    # dfirst/dlast are not checked here. On the stream path a restart between two drops makes the
    # range span two streams, so dlast - dfirst means nothing there.
    errs = []
    if s["rx"] != s["proc"] + s["drop"] + s.get("lvl", 0):
        errs.append(f"rx {s['rx']} != proc {s['proc']} + drop {s['drop']} + lvl {s.get('lvl', 0)}")
    # The frame after a drop hole is still queued while lvl > 0; once the ring has drained the consumer has seen it.
    if s.get("lvl", 0) == 0 and s.get("lost", s["drop"]) < s["drop"]:
        errs.append(f"lost {s['lost']} < drop {s['drop']}: ring drops must show up as sequence holes")
    if sent is not None and s["rx"] > sent:
        errs.append(f"device rx {s['rx']} > host sent {sent}")
    return errs
