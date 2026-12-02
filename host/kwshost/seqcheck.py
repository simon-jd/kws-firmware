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


def settled(earlier: dict, later: dict) -> bool:
    """True when the frame after every ring drop counted in `later` has been consumed.

    `earlier` and `later` are two S lines of one run, earlier first. The drop count did
    not change between them, so every frame received after `earlier` (rx went up by N)
    entered the ring. The ring is FIFO and holds lvl frames at `later`; N > lvl means the
    first frame received after `earlier` has been consumed. Frames are offered in seq
    order, so the frame after the last drop was offered no later than that one: it has
    been consumed too, and the hole before it is counted. The timer lower bound then
    holds for `later` at any lvl (final=True, settled=True in check_accounting). For two
    adjacent S lines, a `kws reset` or a reboot between them makes rx go down, and then
    this is False; lines further apart can hide one.
    """
    return later["drop"] == earlier["drop"] and later["rx"] - earlier["rx"] > later.get("lvl", 0)


def check_accounting(
    s: dict,
    path: str = "timer",
    sent: int | None = None,
    final: bool = True,
    slots: int | None = None,
    report_lost: bool = False,
    strict: bool = True,
    settled: bool = False,
) -> list[str]:
    """Errors in one KWS S line. path is "timer", "stream" or "unknown".

    "unknown" (the input path is not known, e.g. a log with no V line) applies only the
    rules that hold on both paths: identity, and with `sent` both sent bounds (on the timer
    path lost <= drop implies the transport bound). The timer bounds on lost are left out.

    strict (the default): a field a rule reads must be in the line, else the only error
    is "S line has no <field>" (rx, proc, drop, lost, lvl; hwm with `slots`; rep_lost with
    `report_lost`). lvl= and rep_lost= are frozen S fields, so a firmware that stops
    printing one fails the tests. strict=False is for logs of older images that had no
    lvl (taken as 0); `kwshost check` reads those.

    Every S line is a consistent snapshot (taken under irq_lock), so the rules that hold
    at every instant are checked on every call:

    - both paths: rx == proc + drop + lvl
    - timer path: lost <= drop. Every timer-path hole is a ring drop, and a `kws reset`
      keeps a drop mark so this stays true after a reset
    - slots given: hwm <= slots and lvl <= hwm
    - report_lost: rep_lost == 0

    The timer lower bound is a final-line rule, gated by `final` (default true, so a
    check of one line keeps its meaning). `check_log` passes final=False for every line
    except the last. The board and app tests pass final=True for a line that is settled
    (see `settled`); the board checks also pass settled=True, which lifts the lvl == 0
    condition below.

    - timer path, final, and lvl == 0 (or settled): lost >= drop. Mid-run the consumer
      can drain the ring before the frame after the last drop has arrived (one 10 ms
      period), and for that moment lvl is 0 with lost one below drop; with frames still
      queued, the frame after a drop may not have been consumed yet. `settled` (the
      caller checked `settled()` against the S line before) rules both out. The stream
      path has no lower bound:
      the host decides the next seq, and a drop just before the host stops, or just
      before a restart, is not a sequence hole.
    - sent given: rx <= sent on either path. On the stream path also
      lost <= drop + max(sent - rx, 0). A hole is a ring drop or a frame lost in
      transport. That bound is not gated by `final`; it is a final-line rule because
      `sent` is the host's frame count for the whole run, and `check_log` passes it only
      to the last line. Only a host that sent contiguous seqs may pass `sent`. Transport
      loss inside the bound is not itself an error.
    """
    # dfirst/dlast are not checked here. On the stream path a restart between two drops makes the
    # range span two streams, so dlast - dfirst means nothing there.
    if path not in ("timer", "stream", "unknown"):
        raise ValueError(f"unknown path {path!r}")
    if strict:
        need = ["rx", "proc", "drop", "lost", "lvl"]
        need += ["hwm"] if slots is not None else []
        need += ["rep_lost"] if report_lost else []
        missing = [k for k in need if k not in s]
        if missing:
            return [f"S line has no {', '.join(missing)}"]
    errs: list[str] = []
    lvl = s.get("lvl", 0)
    drop = s["drop"]
    lost = s.get("lost", drop)
    if s["rx"] != s["proc"] + drop + lvl:
        errs.append(f"rx {s['rx']} != proc {s['proc']} + drop {drop} + lvl {lvl}")
    # Every timer-path hole is a ring drop, including while the ring still holds frames.
    if path == "timer" and lost > drop:
        errs.append(f"lost {lost} > drop {drop}: holes that are not ring drops")
    # While lvl > 0 the frame after a hole may still be queued. A drained timer ring has seen it,
    # but only once the run has settled: one period after the last drop, lvl can already be 0.
    # A stream drop at the end of a session, or just before a restart, never gets that frame.
    if final and path == "timer" and (lvl == 0 or settled) and lost < drop:
        errs.append(f"lost {lost} < drop {drop}: ring drops must show up as sequence holes")
    if sent is not None and s["rx"] > sent:
        errs.append(f"device rx {s['rx']} > host sent {sent}")
    if sent is not None and path in ("stream", "unknown"):
        transport = max(sent - s["rx"], 0)
        if lost > drop + transport:
            errs.append(f"lost {lost} > drop {drop} + transport {transport}")
    if slots is not None:
        hwm = s["hwm"]
        if hwm > slots:
            errs.append(f"hwm {hwm} > slots {slots}")
        if lvl > hwm:
            errs.append(f"lvl {lvl} > hwm {hwm}")
    if report_lost and s.get("rep_lost", 0) != 0:
        errs.append(f"report queue lost {s['rep_lost']} lines")
    return errs


def check_log(
    s_lines,
    path: str,
    sent: int | None = None,
    last_is_final: bool = True,
    slots: int | None = None,
    report_lost: bool = False,
    strict: bool = True,
) -> list[str]:
    """Errors in every S line of one run, prefixed with the line's index and rx.

    Each line is checked with final=False. The last line is checked with
    final=last_is_final, and it is the only line that receives `sent`. Both the timer
    lower bound (lvl == 0 implies lost >= drop) and the stream transport bound are
    final-line rules: the lower bound waits until the frame after the last drop has
    arrived, and `sent` is the host's frame count for the whole run. An empty list has
    nothing to check.
    """
    errs: list[str] = []
    n = len(s_lines)
    if n == 0:
        return errs
    last = n - 1
    for i, s in enumerate(s_lines):
        line_errs = check_accounting(
            s,
            path=path,
            sent=sent if i == last else None,
            final=last_is_final if i == last else False,
            slots=slots,
            report_lost=report_lost,
            strict=strict,
        )
        for e in line_errs:
            errs.append(f"S line {i} (rx={s['rx']}): {e}")
    return errs
