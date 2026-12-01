"""Parser for the device output lines (KWS V / R / S / U) and latency statistics."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

_LINE = re.compile(r"(?:^|\s|\x1b\[[0-9;]*m)KWS ([A-Z]) (.*)$")  # may follow a shell prompt
_REQUIRED = {
    "V": {"fw", "git", "slot", "img", "clk", "model"},
    "R": {"w", "seq", "top", "lbl", "score", "t_last", "t_res", "inf_us", "gap", "miss"},
    "S": {"rx", "proc", "drop", "lost", "hwm", "run", "skip", "miss"},
    "U": {"st", "checked", "bad", "act"},  # upgrade self-test verdict
}
_STR = {"fw", "git", "img", "model", "clip", "lbl", "st", "act"}
_IGNORED = {"F"}  # feature dump rows (shell `kws features`), read by the board tests directly


@dataclass
class ResultLog:
    v: list = field(default_factory=list)
    r: list = field(default_factory=list)
    s: list = field(default_factory=list)
    u: list = field(default_factory=list)
    malformed: int = 0
    other: int = 0  # non-KWS lines (boot banner, printk)


def parse_line(line: str):
    """Return (type, dict) or None if the line is not a KWS line; raise ValueError if malformed."""
    m = _LINE.search(line.strip())
    if not m:
        return None
    typ, rest = m.groups()
    if typ in _IGNORED:
        return None
    if typ not in _REQUIRED:
        raise ValueError(f"unknown type {typ}")
    d = {}
    for tok in rest.split():
        k, sep, val = tok.partition("=")
        if not sep:
            raise ValueError(f"bad token {tok!r}")
        if k in _STR:
            d[k] = val
        else:
            try:
                d[k] = int(val, 0)
            except ValueError as e:
                raise ValueError(f"{k}={val!r} not an integer") from e
    missing = _REQUIRED[typ] - d.keys()
    if missing:
        raise ValueError(f"missing {sorted(missing)}")
    return typ, d


def parse_lines(lines) -> ResultLog:
    log = ResultLog()
    for line in lines:
        try:
            p = parse_line(line)
        except ValueError:
            log.malformed += 1
            continue
        if p is None:
            if line.strip():
                log.other += 1
            continue
        typ, d = p
        {"V": log.v, "R": log.r, "S": log.s, "U": log.u}[typ].append(d)
    return log


def percentile(xs, p: float):
    """Nearest-rank percentile (no interpolation: every reported value was actually observed)."""
    xs = sorted(xs)
    if not xs:
        return None
    k = max(1, math.ceil(p / 100 * len(xs)))
    return xs[k - 1]


def latency_stats(rs) -> dict:
    """Latency = t_res - t_last (last frame received -> result), microseconds, u32 wrap-safe."""
    lat = [(r["t_res"] - r["t_last"]) & 0xFFFFFFFF for r in rs]
    inf = [r["inf_us"] for r in rs]
    n = len(rs)
    return {
        "n": n,
        "lat_p50_us": percentile(lat, 50),
        "lat_p99_us": percentile(lat, 99),
        "lat_max_us": max(lat) if lat else None,
        "inf_p50_us": percentile(inf, 50),
        "inf_max_us": max(inf) if inf else None,
        "miss_ratio": (sum(r["miss"] for r in rs) / n) if n else 0.0,
        "gap_windows": sum(1 for r in rs if r["gap"]),
    }
