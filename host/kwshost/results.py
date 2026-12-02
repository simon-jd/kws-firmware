"""Parser for the device output lines (KWS V / R / S / U / F / E; I is ignored) and latency statistics."""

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
_IGNORED = {"I"}  # I: start-up information (`KWS I stream=ready`). The harness waits for it by substring.


class MalformedLine(ValueError):
    """A KWS line whose type was recognised but whose fields do not parse.

    `typ` is the record letter, so a waiter can tell a bad line of the type it
    asked for from a bad line of some other type.
    """

    def __init__(self, typ: str, message: str):
        super().__init__(message)
        self.typ = typ


@dataclass
class ResultLog:
    v: list = field(default_factory=list)
    r: list = field(default_factory=list)
    s: list = field(default_factory=list)
    u: list = field(default_factory=list)
    malformed: int = 0
    other: int = 0  # non-KWS lines (boot banner, printk)
    e: list[str] = field(default_factory=list)  # text of KWS E lines, in order
    f: list = field(default_factory=list)  # feature dumps: {"w": int, "vals": [int, ...]}


def _parse_f(rest: str) -> dict:
    """`KWS F w=<w> <int> ...`: window index and one INT8 value per model input."""
    toks = rest.split()
    if not toks or not toks[0].startswith("w=") or toks[0] == "w=":
        raise MalformedLine("F", "missing w")
    raw_w = toks[0][2:]
    try:
        w = int(raw_w, 0)
    except ValueError as e:
        raise MalformedLine("F", f"w={raw_w!r} not an integer") from e
    if len(toks) < 2:
        raise MalformedLine("F", "missing values")
    vals: list[int] = []
    for tok in toks[1:]:
        try:
            vals.append(int(tok, 0))
        except ValueError as e:
            raise MalformedLine("F", f"{tok!r} not an integer") from e
    return {"w": w, "vals": vals}


def parse_line(line: str):
    """Return (type, dict) or None if the line is not a KWS record.

    Raise MalformedLine (a ValueError) if the line is a KWS record whose fields
    do not parse. Its `typ` is the record letter.
    """
    stripped = line.strip()
    # Harness notes ('# HH:MM:SS ...', including lines logged during flash) are not device output.
    if stripped.startswith("#"):
        return None
    m = _LINE.search(stripped)
    if not m:
        return None
    typ, rest = m.groups()
    if typ in _IGNORED:
        return None
    # 'KWS E' is free text, a device-side failure: keep it out of the key=value path below.
    if typ == "E":
        return "E", {"text": rest}
    # 'KWS F w=<w>' then bare INT8 values, not key=value pairs. Text that only names the line
    # type (the `kws features` reply "... follow as a KWS F line") is not a record.
    if typ == "F":
        if not rest.startswith("w="):
            return None
        return "F", _parse_f(rest)
    if typ not in _REQUIRED:
        raise MalformedLine(typ, f"unknown type {typ}")
    d = {}
    for tok in rest.split():
        k, sep, val = tok.partition("=")
        if not sep:
            raise MalformedLine(typ, f"bad token {tok!r}")
        if k in _STR:
            d[k] = val
        else:
            try:
                d[k] = int(val, 0)
            except ValueError as e:
                raise MalformedLine(typ, f"{k}={val!r} not an integer") from e
    missing = _REQUIRED[typ] - d.keys()
    if missing:
        raise MalformedLine(typ, f"missing {sorted(missing)}")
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
            # A '#' note returned None above: skip it entirely, do not count it as other.
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                log.other += 1
            continue
        typ, d = p
        if typ == "E":
            log.e.append(d["text"])  # free text after "KWS E ", not a field dict
            continue
        {"V": log.v, "R": log.r, "S": log.s, "U": log.u, "F": log.f}[typ].append(d)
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
