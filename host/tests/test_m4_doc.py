"""Check the CPU-side figures in docs/results/m4.md against the committed logs.

The results table, the second session on the same image, and the comparison
with M2 and the earlier M4 checkout are recomputed from the stage-timing logs.
The image table is checked against the build's image log, and the harness
table against each session's banner, pytest result and flash note.
docs/results/m4/README.md must name the log files present in that directory.

The opening Result paragraph, the paragraph that says the NPU side is not
measured (its clock time is the build log's head line), and the paragraph on
what the busy time is made of are checked the same way. The comparison's claim
that the M2 log sent no console command between the S lines of run 20 and run
220 is checked against that log. docs/plan.md Task 13, up to the next task,
checks the As run paragraph and its two bullets, and that both boxes are still
unticked.
Nothing is built or written.
"""

from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

from checks import SCORE_TOL  # noqa: E402
from kwshost.compare import compare, load_expected  # noqa: E402
from kwshost.constants import CLIP_WINDOWS, FE_COEFFS, FE_COLUMNS  # noqa: E402
from kwshost.results import MalformedLine, latency_stats, parse_line, percentile  # noqa: E402
from kwshost.stages import stage_breakdown  # noqa: E402
from stagecheck import report_bytes  # noqa: E402

PAGE = ROOT / "docs" / "results" / "m4.md"
PLAN = ROOT / "docs" / "plan.md"
M4 = ROOT / "docs" / "results" / "m4"
README = M4 / "README.md"
RESULT = M4 / "2026-12-03T224313Z-test_cpu_stage_timing.log"
SECOND = M4 / "2026-12-03T224433Z-test_cpu_stage_timing.log"
EARLY = M4 / "2026-12-03T203204Z-test_cpu_stage_timing.log"
M2_LOG = ROOT / "docs" / "results" / "m2" / "2026-12-02T182005Z-test_inference_and_latency.log"
M2_PAGE = ROOT / "docs" / "results" / "m2.md"
IMAGE = M4 / "2026-12-03T224220Z-image.log"
BUILD = M4 / "2026-12-03T224220Z-build.log"
EXPECTED = ROOT / "app" / "audio" / "expected_results.csv"

# First S line at run 20 through the first S line at run 220: windows 20..219.
RUN0 = 20
RUN1 = 220
BAUD = 115200
GIT_PREFIX = "9ef9c69ff5c6"

# The page uses U+00B5 and U+2212, not the ASCII substitutes.
MICRO = "\u00b5"
MINUS = "\u2212"

_TS = re.compile(r"^(\d{2}:\d{2}:\d{2}\.\d{3}) (.*)$")
_SESSION = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2}):(\d{2})")
_ZERO_FIELDS = ("skip", "drop", "rep_lost", "miss")


def read_text(path: Path) -> str:
    """Logs keep NUL bytes from resets and may hold a non-UTF-8 byte."""
    return path.read_bytes().decode("utf-8", errors="replace")


def commas(value: int) -> str:
    return f"{value:,}"


def one_dec(value: float) -> str:
    return f"{value:,.1f}"


def busy_pct(breakdown: dict) -> str:
    return f"{100 * breakdown['busy_us'] / breakdown['up_us']:.2f}"


def share_pct(part: int, busy: int) -> str:
    return f"{100 * part / busy:.2f}"


def per(breakdown: dict, key: str) -> str:
    return one_dec(breakdown["per_window_us"][key])


def plain(cell: str) -> str:
    return cell.replace("**", "").strip()


def must(haystack: str, needle: str, label: str) -> None:
    if needle not in haystack:
        raise AssertionError(f"{label}: {needle!r} not found")


def section(text: str, title: str) -> str:
    marker = f"## {title}\n"
    start = text.find(marker)
    if start < 0:
        raise AssertionError(f"no section {title!r}")
    start += len(marker)
    end = text.find("\n## ", start)
    return text[start:] if end < 0 else text[start:end]


def _table_lines(text: str, first: str) -> list[str]:
    hits = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not cells or set("".join(cells)) <= set("-: "):
            continue
        if plain(cells[0]) == first:
            hits.append(line)
    if len(hits) != 1:
        raise AssertionError(f"row {first!r}: {len(hits)} matches")
    return hits


def table_row(text: str, first: str) -> str:
    return _table_lines(text, first)[0]


def table_cells(text: str, first: str) -> list[str]:
    line = table_row(text, first)
    return [plain(c.strip()) for c in line.strip().strip("|").split("|")]


def paragraph(text: str, start: str) -> str:
    lines = text.splitlines()
    hits = [i for i, line in enumerate(lines) if line.startswith(start)]
    if len(hits) != 1:
        raise AssertionError(f"{start!r}: {len(hits)} paragraphs")
    chunk = [lines[hits[0]]]
    for line in lines[hits[0] + 1 :]:
        if not line.strip() or line.startswith("#") or line.startswith("|"):
            break
        chunk.append(line)
    return " ".join(part.strip() for part in chunk)


def bullet(text: str, lead: str) -> str:
    """The list item whose leading bold text is `lead`."""
    lines = text.splitlines()
    prefix = f"- **{lead}"
    hits = [i for i, line in enumerate(lines) if line.startswith(prefix) and line.split("**:", 1)[0] == prefix]
    if len(hits) != 1:
        raise AssertionError(f"bullet {lead!r}: {len(hits)}")
    chunk = [lines[hits[0]]]
    for line in lines[hits[0] + 1 :]:
        if not line.strip() or line.startswith("- ") or line.startswith("#"):
            break
        chunk.append(line)
    return " ".join(part.strip() for part in chunk)


def session_clock(path: Path) -> str:
    matched = re.search(r"T(\d{2})(\d{2})(\d{2})Z", path.name)
    if matched is None:
        raise AssertionError(f"no session stamp in {path.name}")
    return f"{matched.group(1)}:{matched.group(2)}:{matched.group(3)}"


def stamp_of(date: str, hour: str, minute: str, second: str) -> str:
    return f"{date}T{hour}{minute}{second}Z"


@dataclass
class Capture:
    clock: str
    s0_ts: str
    s1_ts: str
    s0: dict
    s1: dict
    between_s: list
    breakdown: dict
    texts: list
    recs: list
    lat: list
    inf: list
    stats: dict
    inf_min: int
    inf_p99: int
    lat_min: int
    extra_min: int
    extra_max: int
    nbytes: int
    line_us: int
    ratio: str
    labels: object
    banner: dict
    verdict: dict

    @property
    def git(self) -> str:
        return self.banner["git"]


def device_record(body: str):
    """parse_line, or None when a reset spliced a boot banner onto a half-printed record.

    parse_lines counts that as malformed and skips it. It is not a window, and a
    '#' note that quotes an older line is already excluded by console_lines.
    """
    try:
        return parse_line(body)
    except MalformedLine:
        return None


def console_lines(text: str) -> list[tuple[str, str]]:
    """Device lines only. A line starting with '#' is a harness note.

    Notes quote earlier console text (`# ... during flash: KWS ...`) and must
    not supply S0, S1 or a window.
    """
    lines = []
    for raw in text.splitlines():
        if raw.startswith("#"):
            continue
        matched = _TS.match(raw)
        if matched is None:
            raise AssertionError(f"not a console line: {raw[:80]!r}")
        lines.append((matched.group(1), matched.group(2)))
    return lines


def parse_console(text: str, clock: str) -> Capture:
    lines = console_lines(text)
    parsed = []
    for timestamp, body in lines:
        parsed.append((timestamp, body, device_record(body)))

    def s_at(run: int, after: int) -> int:
        for index in range(after, len(parsed)):
            record = parsed[index][2]
            if record is not None and record[0] == "S" and record[1]["run"] == run:
                return index
        raise AssertionError(f"no console S line with run={run}")

    s0_at = s_at(RUN0, 0)
    s1_at = s_at(RUN1, s0_at + 1)
    recs = []
    texts = []
    for index in range(s0_at + 1, s1_at):
        record = parsed[index][2]
        if record is not None and record[0] == "R":
            recs.append(record[1])
            texts.append(parsed[index][1])
    windows = [record["w"] for record in recs]
    if windows != list(range(RUN0, RUN1)):
        raise AssertionError(f"R windows {windows[:2]}..{windows[-2:]} ({len(windows)})")

    s0 = parsed[s0_at][2][1]
    s1 = parsed[s1_at][2][1]
    between_s = [
        parsed[index][2][1]
        for index in range(s0_at, s1_at + 1)
        if parsed[index][2] is not None and parsed[index][2][0] == "S"
    ]
    breakdown = stage_breakdown(s0, s1, recs)
    bodies = [body for _timestamp, body in lines]
    nbytes = report_bytes(bodies, s0_at, s1_at)
    # 10 bit times per byte. The page rounds that to microseconds; the ratio
    # divides by the unrounded time, as the log's rep/line note does.
    line_us = round(nbytes * 10 / BAUD * 1_000_000)
    ratio = f"{breakdown['rep_us'] / (nbytes * 10 / BAUD * 1e6):.3f}"
    lat = [(record["t_res"] - record["t_last"]) & 0xFFFFFFFF for record in recs]
    inf = [record["inf_us"] for record in recs]
    stats = latency_stats(recs)
    extra = [one - other for one, other in zip(lat, inf)]
    banners = [record[1] for _ts, _body, record in parsed if record is not None and record[0] == "V"]
    verdicts = [record[1] for _ts, _body, record in parsed if record is not None and record[0] == "U"]
    if not banners or not verdicts:
        raise AssertionError(f"banner {len(banners)} verdict {len(verdicts)}")
    return Capture(
        clock=clock,
        s0_ts=parsed[s0_at][0],
        s1_ts=parsed[s1_at][0],
        s0=s0,
        s1=s1,
        between_s=between_s,
        breakdown=breakdown,
        texts=texts,
        recs=recs,
        lat=lat,
        inf=inf,
        stats=stats,
        inf_min=min(inf),
        inf_p99=percentile(inf, 99),
        lat_min=min(lat),
        extra_min=min(extra),
        extra_max=max(extra),
        nbytes=nbytes,
        line_us=line_us,
        ratio=ratio,
        labels=compare(texts, load_expected(EXPECTED)),
        banner=banners[-1],
        verdict=verdicts[-1],
    )


def load(path: Path) -> Capture:
    return parse_console(read_text(path), session_clock(path))


def rep_line_note(text: str) -> tuple[str, int]:
    found = []
    for line in text.splitlines():
        if not line.startswith("#"):
            continue
        matched = re.search(r"rep/line=([0-9]+\.[0-9]+) bytes=(\d+) baud=115200\s*$", line)
        if matched:
            found.append((matched.group(1), int(matched.group(2))))
    if len(found) != 1:
        raise AssertionError(f"rep/line notes: {len(found)}")
    return found[0]


def timing_note(text: str) -> dict:
    found = []
    for line in text.splitlines():
        if not line.startswith("#"):
            continue
        matched = re.search(r"timing (\{.*\})\s*$", line)
        if matched:
            found.append(ast.literal_eval(matched.group(1)))
    if len(found) != 1:
        raise AssertionError(f"timing notes: {len(found)}")
    note = found[0]
    for key in ("inf_p50_us", "lat_p50_us"):
        if key not in note:
            raise AssertionError(f"timing note missing {key}")
    return note


def stayed_zero(cap: Capture) -> None:
    for snap in cap.between_s:
        for name in _ZERO_FIELDS:
            if snap[name] != 0:
                raise AssertionError(f"S run={snap['run']} {name}={snap[name]}")


def us_change(delta: float) -> str:
    if delta < 0:
        word = "lower"
    elif delta > 0:
        word = "higher"
    else:
        word = "unchanged"
    return f"{one_dec(abs(delta))} {MICRO}s {word}"


def span(deltas: list[int]) -> str:
    """How far the later session sits from the earlier one, low to high."""
    low, high = min(deltas), max(deltas)
    if high <= 0:
        return f"{-high} to {-low} {MICRO}s lower"
    if low >= 0:
        return f"{low} to {high} {MICRO}s higher"
    return f"{low} to {high} {MICRO}s"


def signed_amount(delta: int, base: int) -> str:
    sign = MINUS if delta < 0 else ""
    percent = abs(100 * delta / base)
    return f"{sign}{commas(abs(delta))} {MICRO}s over the capture, {sign}{percent:.1f} %"


def check_results(page: str) -> None:
    cap = load(RESULT)
    note_ratio, note_bytes = rep_line_note(read_text(RESULT))
    if (note_ratio, note_bytes) != (cap.ratio, cap.nbytes):
        raise AssertionError(
            f"rep/line note {note_ratio} bytes={note_bytes}, computed {cap.ratio} bytes={cap.nbytes}"
        )
    stayed_zero(cap)
    labels = cap.labels
    if labels.mismatches:
        raise AssertionError(f"label mismatches {sorted(labels.mismatches)[:5]}")
    if labels.max_score_diff > SCORE_TOL:
        raise AssertionError(f"max score difference {labels.max_score_diff} > {SCORE_TOL}")
    breakdown = cap.breakdown
    misses = sum(record["miss"] for record in cap.recs)
    skip = cap.s1["skip"] - cap.s0["skip"]
    drop = cap.s1["drop"] - cap.s0["drop"]
    title = f"Results (session {cap.clock}, windows {RUN0} to {RUN1 - 1})"
    body = section(page, title)
    intro = paragraph(body, "S0 is the S line")
    must(
        intro,
        f"S0 is the S line of `run={RUN0}` ({cap.s0_ts}), S1 that of `run={RUN1}` ({cap.s1_ts})",
        "S0/S1 timestamps",
    )
    must(intro, "`skip`, `drop`, `rep_lost` and `miss` stay 0 in between.", "counters stay 0")
    must(section(page, "What the test measures"), f"score tolerance of {SCORE_TOL}", "score tolerance")

    up_per = one_dec(breakdown["up_us"] / breakdown["windows"])
    idle_per = one_dec(breakdown["idle_us"] / breakdown["windows"])
    rows = {
        "Wall time": (
            f"`t_up` {commas(breakdown['up_us'])} {MICRO}s over {breakdown['windows']} windows",
            f"({up_per} {MICRO}s per window",
        ),
        "CPU busy time (idle-thread view)": (
            f"`t_busy` {commas(breakdown['busy_us'])} {MICRO}s = {busy_pct(breakdown)} %",
            f"idle {commas(breakdown['idle_us'])} {MICRO}s ({idle_per} {MICRO}s per window)",
        ),
        "Inference (`t_inf`)": (
            f"{per(breakdown, 'inf')} {MICRO}s per window",
            f"{share_pct(breakdown['inf_us'], breakdown['busy_us'])} % of the busy time",
            (
                f"sum to {commas(breakdown['inf_us_sum'])} {MICRO}s against "
                f"`t_inf` {commas(breakdown['inf_us'])} {MICRO}s"
            ),
            (
                f"min {commas(cap.inf_min)}, median {commas(cap.stats['inf_p50_us'])}, "
                f"P99 {commas(cap.inf_p99)}, max {commas(cap.stats['inf_max_us'])} {MICRO}s"
            ),
        ),
        "Report thread printing (`t_rep`)": (
            f"{per(breakdown, 'rep')} {MICRO}s per window",
            f"{share_pct(breakdown['rep_us'], breakdown['busy_us'])} % of the busy time",
            f"printed {commas(cap.nbytes)} bytes",
            f"{commas(cap.line_us)} {MICRO}s of line time at {BAUD} Bd",
            f"`t_rep` is {cap.ratio} of the line time",
        ),
        "Front end (`t_fe`)": (
            f"{per(breakdown, 'fe')} {MICRO}s per window",
            f"{share_pct(breakdown['fe_us'], breakdown['busy_us'])} % of the busy time",
        ),
        "Rest": (
            f"{per(breakdown, 'rest')} {MICRO}s per window",
            f"{share_pct(breakdown['rest_us'], breakdown['busy_us'])} % of the busy time",
        ),
        "End-to-end: last frame to result": (
            (
                f"min {commas(cap.lat_min)}, P50 {commas(cap.stats['lat_p50_us'])}, "
                f"P99 {commas(cap.stats['lat_p99_us'])}, max {commas(cap.stats['lat_max_us'])} {MICRO}s"
            ),
            f"{cap.extra_min} to {cap.extra_max} {MICRO}s",
        ),
        "Deadline, accounting": (
            (
                f"{misses} misses, {cap.stats['gap_windows']} gap windows, "
                f"`skip {skip}`, `drop {drop}`, `rep_lost {breakdown['rep_lost']}`"
            ),
            f"ring HWM {cap.s1['hwm']} of {cap.banner['slots']}",
            f"arena {commas(cap.s1['ram_arena'])} B",
            f"(`stack_min`) {commas(cap.s1['stack_min'])} B",
        ),
        "Labels vs `expected_results.csv`": (
            f"{labels.matches} of {labels.windows} windows match",
            f"max score difference {labels.max_score_diff}",
        ),
        "Self-test verdict in the capture": (
            f"st={cap.verdict['st']} checked={cap.verdict['checked']} bad={cap.verdict['bad']}",
            f"act={cap.verdict['act']}",
        ),
    }
    for first, needles in rows.items():
        row = table_row(body, first)
        for needle in needles:
            must(row, needle, first)


def check_second_session(page: str) -> None:
    result, second = load(RESULT), load(SECOND)
    if second.texts != result.texts:
        raise AssertionError("second session R lines differ from the result session")
    for key in ("up_us", "fe_us", "inf_us", "rest_us"):
        if second.breakdown[key] != result.breakdown[key]:
            raise AssertionError(
                f"{key}: result {result.breakdown[key]} second {second.breakdown[key]}"
            )
    diff = second.breakdown["rep_us"] - result.breakdown["rep_us"]
    word = "over" if diff >= 0 else "under"
    per_window = one_dec(abs(diff) / second.breakdown["windows"])
    body = section(page, f"Results (session {result.clock}, windows {RUN0} to {RUN1 - 1})")
    text = paragraph(body, "The second session on the same image")
    must(text, f"({second.clock}, S0 {second.s0_ts}, S1 {second.s1_ts})", "second S0/S1")
    n = len(result.texts)
    must(text, f"the {n} R lines are the same text as in the first session, field for field", "R lines")
    must(text, "`t_up`, `t_fe`, `t_inf` and the rest are the same to the microsecond", "same deltas")
    must(
        text,
        (
            f"`t_rep` is {commas(second.breakdown['rep_us'])} {MICRO}s against "
            f"{commas(result.breakdown['rep_us'])} {MICRO}s "
            f"({commas(abs(diff))} {MICRO}s {word} the capture, {per_window} {MICRO}s per window)"
        ),
        "t_rep difference",
    )
    must(text, f"busy share is again {busy_pct(second.breakdown)} %", "second busy share")


def _captures() -> tuple[Capture, Capture, Capture, Capture]:
    return load(M2_LOG), load(EARLY), load(RESULT), load(SECOND)


def check_comparison(page: str) -> None:
    caps = _captures()
    body = section(page, "Against M2 and the earlier M4 session")
    header = table_cells(body, f"Per window ({MICRO}s)")
    if len(header) != 5:
        raise AssertionError(f"comparison header has {len(header)} cells")
    for index, cap in enumerate(caps, start=1):
        cell = header[index]
        if cap.git not in cell:
            raise AssertionError(f"column {index} {cell!r} does not name {cap.git}")
        if index > 1 and cap.clock not in cell:
            raise AssertionError(f"column {index} {cell!r} does not name {cap.clock}")
    rows = {
        "Busy share": lambda cap: f"{busy_pct(cap.breakdown)} %",
        "`t_fe`": lambda cap: per(cap.breakdown, "fe"),
        "`t_inf`": lambda cap: per(cap.breakdown, "inf"),
        "`t_rep`": lambda cap: per(cap.breakdown, "rep"),
        "Rest": lambda cap: per(cap.breakdown, "rest"),
        "`inf_us` median / max": (
            lambda cap: f"{commas(cap.stats['inf_p50_us'])} / {commas(cap.stats['inf_max_us'])}"
        ),
        "Last frame to result P50 / P99 / max": (
            lambda cap: (
                f"{commas(cap.stats['lat_p50_us'])} / {commas(cap.stats['lat_p99_us'])} / "
                f"{commas(cap.stats['lat_max_us'])}"
            )
        ),
        "Last frame to result minus `inf_us`": lambda cap: f"{cap.extra_min} to {cap.extra_max}",
    }
    for first, fmt in rows.items():
        got = table_cells(body, first)
        if len(got) != 5:
            raise AssertionError(f"{first}: {len(got)} cells")
        for index, cap in enumerate(caps, start=1):
            expected = fmt(cap)
            if got[index] != expected:
                raise AssertionError(f"{first} column {index}: page {got[index]!r}, log {expected!r}")


def _same_labels(left: Capture, right: Capture) -> bool:
    if len(left.recs) != len(right.recs):
        return False
    keys = ("w", "top", "lbl", "score")
    return all(a[key] == b[key] for a, b in zip(left.recs, right.recs) for key in keys)


def check_bullets(page: str) -> None:
    m2, early, result, _second = _captures()
    if m2.texts != early.texts:
        raise AssertionError("M2 and e8cd4b5 R lines differ")
    for key in ("fe_us", "inf_us", "rest_us"):
        if m2.breakdown[key] != early.breakdown[key]:
            raise AssertionError(f"{key}: M2 {m2.breakdown[key]} early {early.breakdown[key]}")
    if not _same_labels(early, result):
        raise AssertionError("e8cd4b5 and 9ef9c69 labels or scores differ")
    note = timing_note(read_text(M2_LOG))
    d_inf = abs(note["inf_p50_us"] - m2.stats["inf_p50_us"])
    d_lat = abs(note["lat_p50_us"] - m2.stats["lat_p50_us"])
    rep_diff = abs(m2.breakdown["rep_us"] - early.breakdown["rep_us"])
    fe_delta = result.breakdown["fe_us"] - early.breakdown["fe_us"]
    inf_delta = [b - a for a, b in zip(early.inf, result.inf)]
    lat_delta = [b - a for a, b in zip(early.lat, result.lat)]
    body = section(page, "Against M2 and the earlier M4 session")

    same = bullet(body, f"`{m2.git}` and `{early.git}`")
    must(same, f"the {len(m2.texts)} R lines are the same text", "M2 R lines")
    must(same, "`t_fe`, `t_inf` and the rest are the", "M2 stages")
    must(same, "same to the microsecond", "M2 stages")
    must(same, f"`t_rep` differs by {commas(rep_diff)} {MICRO}s", "t_rep difference")
    must(
        same,
        (
            f"inference median {commas(note['inf_p50_us'])} {MICRO}s, "
            f"last frame to result P50 {commas(note['lat_p50_us'])} {MICRO}s"
        ),
        "M2 1000-window figures",
    )
    must(same, f"within {d_inf} {MICRO}s and {d_lat} {MICRO}s", "M2 200-window agreement")

    moved = bullet(body, f"`{early.git}` to `{result.git}`")
    n = len(result.texts)
    must(moved, f"the labels and scores of the {n} windows are the same", "labels")
    fe_per = result.breakdown["per_window_us"]["fe"] - early.breakdown["per_window_us"]["fe"]
    must(moved, f"`t_fe` is {us_change(fe_per)}", "t_fe")
    must(
        moved,
        f"`t_inf` {us_change(result.breakdown['per_window_us']['inf'] - early.breakdown['per_window_us']['inf'])}",
        "t_inf",
    )
    must(
        moved,
        f"the rest {us_change(result.breakdown['per_window_us']['rest'] - early.breakdown['per_window_us']['rest'])}",
        "rest",
    )
    must(
        moved,
        f"`t_rep` {us_change(result.breakdown['per_window_us']['rep'] - early.breakdown['per_window_us']['rep'])}",
        "t_rep",
    )
    must(moved, signed_amount(fe_delta, early.breakdown["fe_us"]), "t_fe total")
    must(moved, f"each window's `inf_us` is {span(inf_delta)}", "inf_us range")
    must(moved, f"last-frame-to-result time {span(lat_delta)}", "latency range")
    must(
        moved,
        f"from {busy_pct(early.breakdown)} % to {busy_pct(result.breakdown)} %",
        "busy share",
    )


def image_facts(text: str) -> dict:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    signed, binary = lines[0].split(), lines[1].split()
    if len(signed) != 2 or not signed[1].endswith("zephyr.signed.bin"):
        raise AssertionError(f"signed image line: {lines[0]!r}")
    if len(binary) != 2 or not binary[1].endswith("zephyr.bin") or binary[1].endswith("zephyr.signed.bin"):
        raise AssertionError(f"image line: {lines[1]!r}")
    try:
        rev = lines.index("revision strings in zephyr.bin:")
    except ValueError as exc:
        raise AssertionError("image log has no revision strings") from exc
    options = [line for line in lines[rev + 2 :] if line.startswith("CONFIG_")]
    if not options or lines[rev + 1].startswith("CONFIG_"):
        raise AssertionError(f"revision string {lines[rev + 1]!r}")
    return {"signed": signed[0], "binary": binary[0], "git": lines[rev + 1], "options": options}


def build_facts(text: str) -> dict:
    head = re.findall(r"^# (\S+) head=([0-9a-f]+) dirty=(\d+)\s*$", text, re.M)
    after = re.findall(r"^# dirty after:\s*(\d+)\s*$", text, re.M)
    neutron = [line for line in text.splitlines() if "command -v neutron-converter:" in line]
    if len(head) != 1 or len(after) != 1 or len(neutron) != 1:
        raise AssertionError(f"head {head} dirty after {after} neutron {neutron}")
    return {
        "head": head[0][1],
        "dirty_before": int(head[0][2]),
        "dirty_after": int(after[0]),
        "neutron": neutron[0],
        "time": head[0][0],
    }


def build_time_phrase(stamp: str) -> str:
    """`YYYY-MM-DDThh:mm:ssZ` from the build log, as `YYYY-MM-DD at hh:mm:ss UTC`."""
    matched = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})Z", stamp)
    if matched is None:
        raise AssertionError(f"build time {stamp!r}")
    return f"{matched.group(1)} at {matched.group(2)} UTC"


def check_image(page: str) -> None:
    image = image_facts(read_text(IMAGE))
    build = build_facts(read_text(BUILD))
    banner = load(RESULT).banner
    if not image["git"].startswith(GIT_PREFIX) or not build["head"].startswith(image["git"]):
        raise AssertionError(f"image git {image['git']} head {build['head']}")
    if build["dirty_before"] != 0 or build["dirty_after"] != 0:
        raise AssertionError(f"dirty {build['dirty_before']} then {build['dirty_after']}")
    if "command -v neutron-converter: <none>" not in build["neutron"]:
        raise AssertionError(build["neutron"])
    if banner["git"] != image["git"]:
        raise AssertionError(f"banner git {banner['git']} image git {image['git']}")
    body = section(page, "The image under test")
    must(body, IMAGE.name, "image log name")
    must(body, BUILD.name, "build log name")
    must(body, "git status empty before and after", "clean checkout")
    must(page, "command -v neutron-converter", "neutron command")
    must(page, "found nothing", "neutron missing")
    quoted = (
        f"KWS V fw={banner['fw']} git={banner['git']} slot={banner['slot']} img={banner['img']} "
        f"clk={banner['clk']} model={banner['model']} clip={banner['clip']} slots={banner['slots']}"
    )
    must(paragraph(body, "Built on "), quoted, "banner")
    must(table_row(body, "SHA-256 of `zephyr.signed.bin`"), f"`{image['signed']}`", "signed sha")
    must(table_row(body, "SHA-256 of `zephyr.bin`"), f"`{image['binary']}`", "bin sha")
    options = re.findall(r"`(CONFIG_[A-Z0-9_]+=[^`]+)`", table_row(body, "Build options"))
    if options != image["options"]:
        raise AssertionError(f"build options page {options} log {image['options']}")
    model = table_row(body, "Model, clip")
    must(model, f"`{banner['model']}`", "model")
    must(model, f"`{banner['clip']}`", "clip")
    if banner["clk"] % 1_000_000 != 0:
        raise AssertionError(f"clk {banner['clk']} is not a whole MHz")
    must(table_row(body, "Clock"), f"{banner['clk'] // 1_000_000} MHz", "clock")


def check_harness(page: str) -> None:
    body = section(page, "Harness sessions")
    rows = []
    for line in body.splitlines():
        if not line.startswith("|"):
            continue
        cells = [plain(c.strip()) for c in line.strip().strip("|").split("|")]
        if not cells:
            continue
        matched = _SESSION.fullmatch(cells[0])
        if matched:
            rows.append((matched, cells))
    logs = sorted(M4.glob("2026-12-03T*-test_cpu_stage_timing.log"))
    stamps = {stamp_of(*matched.groups()) for matched, _cells in rows}
    file_stamps = set()
    for path in logs:
        found = re.search(r"(\d{4}-\d{2}-\d{2})T(\d{2})(\d{2})(\d{2})Z", path.name)
        if found is None:
            raise AssertionError(path.name)
        file_stamps.add(stamp_of(*found.groups()))
    if stamps != file_stamps:
        raise AssertionError(f"session rows {sorted(stamps)} logs {sorted(file_stamps)}")
    for matched, cells in rows:
        stamp = stamp_of(*matched.groups())
        timing = M4 / f"{stamp}-test_cpu_stage_timing.log"
        board = M4 / f"{stamp}-board-test-m4.log"
        cap = load(timing)
        if cap.git not in cells[1]:
            raise AssertionError(f"{stamp} banner git {cap.git} not in {cells[1]!r}")
        board_text = read_text(board)
        if "1 passed, 1 skipped" not in board_text:
            raise AssertionError(f"{board.name} does not report 1 passed, 1 skipped")
        if "test_m4_npu" not in board_text or "test_m4_npu" not in cells[2]:
            raise AssertionError(f"{stamp} skip does not name test_m4_npu")
        if "1 passed" not in cells[2] or "skipped" not in cells[2]:
            raise AssertionError(f"{stamp} result cell {cells[2]!r}")
        calls = re.findall(r"flash\.sh: (\d+) programmer calls", read_text(timing))
        if len(calls) != 1:
            raise AssertionError(f"{timing.name} programmer notes {calls}")
        phrase = f"{calls[0]} programmer calls"
        if phrase not in cells[3]:
            raise AssertionError(f"{stamp} flashing cell {cells[3]!r}, log {phrase}")
    for path in sorted(M4.glob("2026-12-03T*.log")):
        if b"timed out" in path.read_bytes():
            raise AssertionError(f"{path.name} contains 'timed out'")


def check_readme() -> None:
    text = README.read_text(encoding="utf-8")
    listed = set(re.findall(r"`([^`]+\.log)`", text)) | set(re.findall(r"\]\(([^)]+\.log)\)", text))
    present = {path.name for path in M4.glob("*.log")}
    if listed != present:
        raise AssertionError(f"README {sorted(listed)} directory {sorted(present)}")
    for path in sorted(M4.iterdir()):
        if path.is_file() and b"/home/" in path.read_bytes():
            raise AssertionError(f"{path.name} contains /home/")


# The plan quotes this many leading characters of a banner git hash.
_SHORT_GIT = 7
_COUNT_WORD = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
)


@lru_cache(maxsize=None)
def _load_path(name: str) -> Capture:
    return load(Path(name))


def _count_word(n: int) -> str:
    if n < 0 or n >= len(_COUNT_WORD):
        raise AssertionError(f"no word for {n}")
    return _COUNT_WORD[n]


def _short_git(git: str) -> str:
    if re.fullmatch(rf"[0-9a-f]{{{_SHORT_GIT},}}", git) is None:
        raise AssertionError(f"banner git {git!r}")
    return git[:_SHORT_GIT]


def _ms(us: float) -> str:
    return one_dec(us / 1000)


def _file_stamp(path: Path) -> str:
    found = re.search(r"(\d{4}-\d{2}-\d{2})T(\d{2})(\d{2})(\d{2})Z", path.name)
    if found is None:
        raise AssertionError(path.name)
    return stamp_of(*found.groups())


def task_section(text: str, number: int) -> str:
    marker = f"### Task {number}:"
    lines = text.splitlines()
    hits = [index for index, line in enumerate(lines) if line.startswith(marker)]
    if len(hits) != 1:
        raise AssertionError(f"{marker}: {len(hits)}")
    start = hits[0]
    end = next(
        (index for index in range(start + 1, len(lines)) if lines[index].startswith("### ")),
        len(lines),
    )
    return "\n".join(lines[start:end])


def _sessions() -> dict:
    """Timing logs grouped into the result checkout and the one earlier checkout."""
    logs = sorted(M4.glob("2026-12-03T*-test_cpu_stage_timing.log"))
    loaded = [(path, _load_path(str(path))) for path in logs]
    result_git = _load_path(str(RESULT)).git
    same = [(path, cap) for path, cap in loaded if cap.git == result_git]
    others = [(path, cap) for path, cap in loaded if cap.git != result_git]
    gits = {cap.git for _path, cap in others}
    if not same or len(gits) != 1:
        raise AssertionError(f"{len(same)} on {result_git}, other gits {sorted(gits)}")
    if max(_file_stamp(path) for path, _cap in others) >= min(_file_stamp(path) for path, _cap in same):
        raise AssertionError("the other checkout is not earlier than the result checkout")
    return {
        "n": len(loaded),
        "n_result": len(same),
        "n_other": len(others),
        "result_git": result_git,
        "other_git": gits.pop(),
    }


def _session_phrase(info: dict) -> str:
    return (
        f"{_count_word(info['n'])} sessions "
        f"({_count_word(info['n_result'])} on `{_short_git(info['result_git'])}`, "
        f"{_count_word(info['n_other'])} earlier on `{_short_git(info['other_git'])}`)"
    )


def _request_lines(text: str) -> list[tuple[str, str]]:
    """Lines whose text after the timestamp starts with '> '.

    A command the harness sent is '# <time> > <command>'. The same words on a
    device line are '<time> > <command>'.
    """
    found = []
    for raw in text.splitlines():
        body = raw[2:] if raw.startswith("# ") else raw
        matched = _TS.match(body)
        if matched is not None and matched.group(2).startswith("> "):
            found.append((matched.group(1), matched.group(2)))
    return found


def _commands_between(text: str, s0_ts: str, s1_ts: str) -> list[str]:
    if not s0_ts < s1_ts:
        raise AssertionError(f"S times {s0_ts} .. {s1_ts}")
    return [f"{stamp} {body}" for stamp, body in _request_lines(text) if s0_ts < stamp < s1_ts]


def check_result_summary(page: str) -> None:
    cap = _load_path(str(RESULT))
    second = _load_path(str(SECOND))
    build = build_facts(read_text(BUILD))
    if build["dirty_before"] != 0 or build["dirty_after"] != 0:
        raise AssertionError(f"dirty {build['dirty_before']} then {build['dirty_after']}")
    if not build["head"].startswith(cap.git):
        raise AssertionError(f"head {build['head']} banner {cap.git}")
    if second.git != cap.git:
        raise AssertionError(f"second git {second.git} result {cap.git}")
    if second.texts != cap.texts:
        raise AssertionError("second session R lines differ from the result session")
    for key in ("up_us", "fe_us", "inf_us", "rest_us"):
        if second.breakdown[key] != cap.breakdown[key]:
            raise AssertionError(f"{key}: result {cap.breakdown[key]} second {second.breakdown[key]}")
    diff = second.breakdown["rep_us"] - cap.breakdown["rep_us"]
    if diff == 0:
        raise AssertionError("report thread time did not differ")
    per_window = one_dec(abs(diff) / second.breakdown["windows"])
    breakdown = cap.breakdown
    misses = sum(record["miss"] for record in cap.recs)
    if misses != 0:
        raise AssertionError(f"{misses} deadlines missed")
    labels = cap.labels
    if labels.mismatches or labels.matches != labels.windows or labels.windows != breakdown["windows"]:
        raise AssertionError(f"labels {labels.matches} of {labels.windows}, windows {breakdown['windows']}")
    text = paragraph(page, "**Result.**")
    must(text, f"clean checkout of `{cap.git}`", "checkout")
    must(text, f"over {breakdown['windows']} consecutive windows", "windows")
    must(text, f"the CPU was busy {busy_pct(breakdown)} %", "busy")
    must(text, f"inference {per(breakdown, 'inf')} {MICRO}s", "inference")
    must(text, f"the report thread printing {per(breakdown, 'rep')} {MICRO}s", "report")
    must(text, f"the front end {per(breakdown, 'fe')} {MICRO}s", "front end")
    must(text, f"everything else {per(breakdown, 'rest')} {MICRO}s", "rest")
    must(text, f"{commas(cap.lat_min)} to {commas(cap.stats['lat_max_us'])} {MICRO}s", "latency")
    must(text, f"(P50 {commas(cap.stats['lat_p50_us'])} {MICRO}s)", "P50")
    must(text, "no deadline was missed", "deadline")
    must(text, f"all {labels.matches} labels match", "labels")
    must(text, "same R lines", "R lines")
    must(text, "differed only in the report thread's time", "report thread")
    must(text, f"({per_window} {MICRO}s per window)", "report difference")


def check_npu_unmeasured(page: str) -> None:
    build = build_facts(read_text(BUILD))
    if "<none>" not in build["neutron"]:
        raise AssertionError(build["neutron"])
    text = paragraph(page, "The December 3 runs measured the CPU alone.")
    must(text, "found nothing", "neutron missing")
    must(text, build_time_phrase(build["time"]), "build time")
    must(text, BUILD.name, "build log")


def m2_run_end(text: str | None = None) -> tuple[int, dict]:
    """Window count of M2's run (its timing note) and the S line printed at that run."""
    text = read_text(M2_LOG) if text is None else text
    n = timing_note(text)["n"]
    hits = []
    for _timestamp, body in console_lines(text):
        record = device_record(body)
        if record is not None and record[0] == "S" and record[1]["run"] == n:
            hits.append(record[1])
    if len(hits) != 1:
        raise AssertionError(f"S lines with run={n}: {len(hits)}")
    return n, hits[0]


def check_busy_makeup(page: str) -> None:
    m2 = _load_path(str(M2_LOG))
    result = _load_path(str(RESULT))
    per_window = result.breakdown["per_window_us"]
    stride_ms = round(result.breakdown["up_us"] / result.breakdown["windows"] / 1000)
    n, end = m2_run_end()
    # M2's own page states the since-boot totals at the end of the run.
    m2_page = " ".join(M2_PAGE.read_text(encoding="utf-8").split())
    must(
        m2_page,
        f"`t_busy` {commas(end['t_busy'])} of `t_up` {commas(end['t_up'])}",
        "M2 page totals",
    )
    text = paragraph(page, "M2 recorded the busy time")
    must(text, "but left open what it is made of", "M2 left open")
    must(
        text,
        f"{one_dec(100 * end['t_busy'] / end['t_up'])} % of the time since boot",
        "M2 busy share since boot",
    )
    must(text, f"the end of the {commas(n)}-window run", "M2 run length")
    must(
        text,
        f"{busy_pct(m2.breakdown)} % over the {m2.breakdown['windows']} windows",
        "M2 busy share over the cut",
    )
    must(text, f"about {_ms(per_window['inf'])} ms of every {stride_ms} ms", "inference")
    must(text, f"about {_ms(per_window['rep'])} ms", "report")
    must(text, f"(ratio {result.ratio})", "uart ratio")
    must(text, f"The front end is {_ms(per_window['fe'])} ms", "front end")
    must(text, f"the rest {_ms(per_window['rest'])} ms", "rest")


def check_m2_quiet(page: str, log_text: str | None = None) -> None:
    text = read_text(M2_LOG) if log_text is None else log_text
    # Same S0/S1 cut as the other checks. No S line for that run fails here.
    cap = parse_console(text, session_clock(M2_LOG))
    commands = _commands_between(text, cap.s0_ts, cap.s1_ts)
    if commands:
        raise AssertionError(f"console command in the {RUN0}..{RUN1} range: {commands[0]}")
    intro = paragraph(
        section(page, "Against M2 and the earlier M4 session"),
        f"The same {cap.breakdown['windows']} windows",
    )
    rel = M2_LOG.relative_to(ROOT).as_posix()
    must(intro, f"the S lines of `run={RUN0}` and `run={RUN1}`", "window range")
    must(intro, f"`{rel}`", "M2 log")
    n, _end = m2_run_end(text)
    must(intro, f"M2's is its {commas(n)}-window run", "M2 run length")
    must(intro, "which sent no console command in this range", "no console command")


def check_task13(plan: str) -> None:
    m2 = _load_path(str(M2_LOG))
    early = _load_path(str(EARLY))
    result = _load_path(str(RESULT))
    if m2.texts != early.texts:
        raise AssertionError("M2 and the earlier M4 R lines differ")
    for key in ("fe_us", "inf_us", "rest_us"):
        if m2.breakdown[key] != early.breakdown[key]:
            raise AssertionError(f"{key}: M2 {m2.breakdown[key]} early {early.breakdown[key]}")
    if m2.breakdown["rep_us"] == early.breakdown["rep_us"]:
        raise AssertionError("report thread time is the same")
    if len(early.lat) != len(result.lat):
        raise AssertionError(f"latency windows {len(early.lat)} and {len(result.lat)}")
    body = task_section(plan, 13)
    boxes = [line for line in body.splitlines() if re.match(r"- \[[ xX]\] ", line)]
    if len(boxes) != 2 or any(not line.startswith("- [x]") for line in boxes):
        raise AssertionError(f"Task 13 boxes are not both ticked: {boxes}")
    if not any("neutron-compiler" in line for line in boxes):
        raise AssertionError("no box for converting the model")
    if not any("CPU" in line and "NPU" in line for line in boxes):
        raise AssertionError("no box for the CPU-vs-NPU comparison")
    build_text = read_text(BUILD)
    build = build_facts(build_text)
    if "<none>" not in build["neutron"]:
        raise AssertionError(build["neutron"])
    if "build frdm-mcuboot OK" not in build_text:
        raise AssertionError("build log did not build frdm-mcuboot")
    for path in sorted(M4.glob("2026-12-03T*-test_cpu_stage_timing.log")):
        board = path.with_name(path.name.replace("test_cpu_stage_timing", "board-test-m4"))
        board_text = read_text(board)
        if "1 passed, 1 skipped" not in board_text or "test_m4_npu" not in board_text:
            raise AssertionError(f"{board.name} is not a skipped NPU comparison")
    if "CONFIG_KWS_INPUT_TIMER=y" not in image_facts(read_text(IMAGE))["options"]:
        raise AssertionError("timer input is not in the image")
    mhz = result.banner["clk"] // 1_000_000
    if result.banner["clk"] != mhz * 1_000_000:
        raise AssertionError(f"clk {result.banner['clk']}")
    misses = sum(record["miss"] for record in result.recs)
    if misses != 0:
        raise AssertionError(f"{misses} misses")
    labels = result.labels
    if labels.mismatches or labels.matches != labels.windows or labels.windows != result.breakdown["windows"]:
        raise AssertionError(f"labels {labels.matches} of {labels.windows}")
    info = _sessions()
    breakdown = result.breakdown
    fe_delta = breakdown["per_window_us"]["fe"] - early.breakdown["per_window_us"]["fe"]
    amount, word = us_change(fe_delta).split(f" {MICRO}s ")
    lat_delta = [later - earlier for earlier, later in zip(early.lat, result.lat)]
    text = paragraph(body, "As run")
    must(text, f"checkout `{_short_git(result.git)}`", "checkout")
    must(text, "`frdm-mcuboot`", "target")
    must(text, "timer input", "timer input")
    must(text, f"{mhz} MHz", "clock")
    must(text, "Both tasks were still open", "December 3 status")
    must(text, "no converted model", "converted model")
    must(text, "no comparison", "comparison")
    must(text, "`test_m4_npu` skipped", "npu skip")
    must(text, _session_phrase(info), "sessions")
    must(text, f"{breakdown['windows']} windows after {RUN0} warm-up results", "windows")
    must(text, f"CPU busy {busy_pct(breakdown)} %", "busy")
    must(text, f"inference {per(breakdown, 'inf')} {MICRO}s", "inference")
    must(text, f"report printing {per(breakdown, 'rep')} {MICRO}s", "report")
    must(text, f"({result.ratio} of the UART line time at {BAUD} Bd)", "uart ratio")
    must(text, f"front end {per(breakdown, 'fe')} {MICRO}s", "front end")
    must(text, f"rest {per(breakdown, 'rest')} {MICRO}s", "rest")
    must(
        text,
        (
            f"P50 {commas(result.stats['lat_p50_us'])} / "
            f"P99 {commas(result.stats['lat_p99_us'])} / "
            f"max {commas(result.stats['lat_max_us'])} {MICRO}s"
        ),
        "latency",
    )
    must(text, "no miss", "no miss")
    must(text, f"{labels.matches} of {labels.windows} labels match", "labels")
    must(text, f"M2's run (`{_short_git(m2.git)}`)", "M2 checkout")
    must(
        text,
        (
            f"`{_short_git(early.git)}` gives the same R lines and stage times "
            "except the report thread"
        ),
        "earlier checkout",
    )
    must(text, f"the front end {amount} {MICRO}s per window {word}", "front end change")
    must(text, f"last frame to result {span(lat_delta)} per window", "latency change")


def _edit(page: str, old: str, new: str) -> str:
    if page.count(old) != 1:
        raise AssertionError(f"{old!r} appears {page.count(old)} times")
    return page.replace(old, new, 1)


def test_results_table_matches_the_session_log():
    check_results(PAGE.read_text(encoding="utf-8"))


def test_second_session_paragraph_matches_the_logs():
    check_second_session(PAGE.read_text(encoding="utf-8"))


def test_comparison_table_matches_the_logs():
    check_comparison(PAGE.read_text(encoding="utf-8"))


def test_comparison_bullets_match_the_logs():
    check_bullets(PAGE.read_text(encoding="utf-8"))


def test_image_under_test_matches_the_build_logs():
    check_image(PAGE.read_text(encoding="utf-8"))


def test_harness_sessions_match_the_logs():
    check_harness(PAGE.read_text(encoding="utf-8"))


def test_readme_lists_the_log_files():
    check_readme()


def test_changed_results_figure_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    check_results(page)
    changed = _edit(page, f"`t_busy` {commas(load(RESULT).breakdown['busy_us'])}", "`t_busy` 14,191,979")
    with pytest.raises(AssertionError, match="14,191,978"):
        check_results(changed)


def test_changed_comparison_figure_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    check_comparison(page)
    changed = _edit(page, "2,487.4 | 2,487.4", "2,487.5 | 2,487.4")
    with pytest.raises(AssertionError, match="2,487.4"):
        check_comparison(changed)


def test_changed_bullet_figure_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    check_bullets(page)
    changed = _edit(page, f"differs by 259 {MICRO}s", f"differs by 260 {MICRO}s")
    with pytest.raises(AssertionError, match="259"):
        check_bullets(changed)


def test_a_note_quoting_an_s_line_does_not_move_the_window():
    """A '#' line that quotes `run=20` is not S0, even when it precedes the console line."""
    real = load(RESULT)
    forged = (
        "# 00:00:00.000 during flash: KWS S rx=1 proc=1 drop=0 lvl=0 lost=0 hwm=1 "
        "run=20 skip=9 miss=4 ram_arena=1 stack_min=1\n"
        + read_text(RESULT)
    )
    cut = parse_console(forged, real.clock)
    assert cut.s0_ts == real.s0_ts
    assert cut.s1_ts == real.s1_ts
    assert cut.texts == real.texts


def test_result_summary_matches_the_opening():
    check_result_summary(PAGE.read_text(encoding="utf-8"))


def test_npu_paragraph_matches_the_build_log():
    check_npu_unmeasured(PAGE.read_text(encoding="utf-8"))


def test_busy_makeup_matches_the_logs():
    check_busy_makeup(PAGE.read_text(encoding="utf-8"))


def test_m2_sent_no_console_command():
    check_m2_quiet(PAGE.read_text(encoding="utf-8"))


def test_task13_as_run_matches_the_logs():
    check_task13(PLAN.read_text(encoding="utf-8"))


def _result_summary_edit(case: str) -> tuple[str, str]:
    cap = _load_path(str(RESULT))
    second = _load_path(str(SECOND))
    breakdown = cap.breakdown
    diff = one_dec(abs(second.breakdown["rep_us"] - breakdown["rep_us"]) / second.breakdown["windows"])
    edits = {
        "busy": (f"the CPU was busy {busy_pct(breakdown)} %", "the CPU was busy 0.00 %"),
        "inference": (f"inference {per(breakdown, 'inf')} {MICRO}s", f"inference 0.0 {MICRO}s"),
        "report": (
            f"the report thread printing {per(breakdown, 'rep')} {MICRO}s",
            f"the report thread printing 0.0 {MICRO}s",
        ),
        "front end": (f"the front end {per(breakdown, 'fe')} {MICRO}s", f"the front end 0.0 {MICRO}s"),
        "rest": (f"everything else {per(breakdown, 'rest')} {MICRO}s", f"everything else 0.0 {MICRO}s"),
        "latency": (
            f"{commas(cap.lat_min)} to {commas(cap.stats['lat_max_us'])} {MICRO}s",
            f"0 to {commas(cap.stats['lat_max_us'])} {MICRO}s",
        ),
        "p50": (
            f"(P50 {commas(cap.stats['lat_p50_us'])} {MICRO}s)",
            f"(P50 0 {MICRO}s)",
        ),
        "rep diff": (f"time ({diff} {MICRO}s per window)", f"time (0.0 {MICRO}s per window)"),
        "labels": (f"all {cap.labels.matches} labels match", "all 0 labels match"),
        "windows": (
            f"over {breakdown['windows']} consecutive windows",
            "over 0 consecutive windows",
        ),
        "checkout": (f"On a clean checkout of `{cap.git}`", "On a clean checkout of `000000000000`"),
        "deadline": ("deadline was missed", "deadline was kept"),
    }
    if case not in edits:
        raise AssertionError(case)
    return edits[case]


@pytest.mark.parametrize(
    "case",
    [
        "busy",
        "inference",
        "report",
        "front end",
        "rest",
        "latency",
        "p50",
        "rep diff",
        "labels",
        "windows",
        "checkout",
        "deadline",
    ],
)
def test_changed_result_summary_is_caught(case):
    page = PAGE.read_text(encoding="utf-8")
    check_result_summary(page)
    old, new = _result_summary_edit(case)
    changed = _edit(page, old, new)
    with pytest.raises(AssertionError):
        check_result_summary(changed)


def _npu_edit(case: str) -> tuple[str, str]:
    phrase = build_time_phrase(build_facts(read_text(BUILD))["time"])
    edits = {
        "time": (phrase, "1999-01-01 at 00:00:00 UTC"),
        "build log": (f"{phrase}\n(`{BUILD.name}`)", f"{phrase}\n(`19990101T000000Z-build.log`)"),
    }
    if case not in edits:
        raise AssertionError(case)
    return edits[case]


@pytest.mark.parametrize("case", ["time", "build log"])
def test_changed_npu_paragraph_is_caught(case):
    page = PAGE.read_text(encoding="utf-8")
    check_npu_unmeasured(page)
    old, new = _npu_edit(case)
    changed = _edit(page, old, new)
    with pytest.raises(AssertionError):
        check_npu_unmeasured(changed)


def _busy_makeup_edit(case: str) -> tuple[str, str]:
    m2 = _load_path(str(M2_LOG))
    result = _load_path(str(RESULT))
    per_window = result.breakdown["per_window_us"]
    n, end = m2_run_end()
    since_boot = one_dec(100 * end["t_busy"] / end["t_up"])
    edits = {
        "70.4": (f"{since_boot} % of the time since boot", "0.0 % of the time since boot"),
        "1,000": (f"of the {commas(n)}-window run", "of the 2,000-window run"),
        "70.98": (f"and {busy_pct(m2.breakdown)} % over the", "and 0.00 % over the"),
        "200": (f"over the {m2.breakdown['windows']} windows compared", "over the 100 windows compared"),
        "left open": ("but left open what it is made of", "and showed what it is made of"),
        "57.8": (f"about {_ms(per_window['inf'])} ms", "about 0.0 ms"),
        "10.6": (f"about {_ms(per_window['rep'])} ms", "about 0.0 ms"),
        "0.968": (f"(ratio {result.ratio})", "(ratio 0.000)"),
        "2.4": (f"The front end is {_ms(per_window['fe'])} ms", "The front end is 0.0 ms"),
        "0.1": (f"the rest {_ms(per_window['rest'])} ms", "the rest 0.0 ms"),
    }
    if case not in edits:
        raise AssertionError(case)
    return edits[case]


@pytest.mark.parametrize(
    "case", ["70.4", "1,000", "70.98", "200", "left open", "57.8", "10.6", "0.968", "2.4", "0.1"]
)
def test_changed_busy_makeup_is_caught(case):
    page = PAGE.read_text(encoding="utf-8")
    check_busy_makeup(page)
    old, new = _busy_makeup_edit(case)
    changed = _edit(page, old, new)
    with pytest.raises(AssertionError):
        check_busy_makeup(changed)


def _shift_ms(stamp: str, delta_ms: int) -> str:
    hour, minute, rest = stamp.split(":")
    second, frac = rest.split(".")
    total = ((int(hour) * 60 + int(minute)) * 60 + int(second)) * 1000 + int(frac) + delta_ms
    if total < 0 or total >= 24 * 60 * 60 * 1000:
        raise AssertionError(f"{stamp} + {delta_ms} ms leaves the day")
    total, frac = divmod(total, 1000)
    total, second = divmod(total, 60)
    hour, minute = divmod(total, 60)
    return f"{hour:02d}:{minute:02d}:{second:02d}.{frac:03d}"


def _with_request_in_range(text: str) -> str:
    cap = parse_console(text, session_clock(M2_LOG))
    when = _shift_ms(cap.s0_ts, 1000)
    if not cap.s0_ts < when < cap.s1_ts:
        raise AssertionError(f"{when} not between {cap.s0_ts} and {cap.s1_ts}")
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if (
            line.startswith(f"{cap.s0_ts} ")
            and f"run={RUN0}" in line
            and "KWS S " in line
            and line[0].isdigit()
        ):
            lines.insert(index + 1, f"{when} > kws stats\n")
            return "".join(lines)
    raise AssertionError("S0 line not found")


def test_m2_console_command_in_the_range_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    log = read_text(M2_LOG)
    check_m2_quiet(page, log)
    forged = _with_request_in_range(log)
    with pytest.raises(AssertionError, match="kws stats"):
        check_m2_quiet(page, forged)


def test_changed_m2_run_length_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    check_m2_quiet(page)
    n, _end = m2_run_end()
    changed = _edit(page, f"M2's is its {commas(n)}-window run", "M2's is its 2,000-window run")
    with pytest.raises(AssertionError, match="M2 run length"):
        check_m2_quiet(changed)


def test_m2_run_end_needs_the_s_line_of_the_last_window():
    text = read_text(M2_LOG)
    n, _end = m2_run_end(text)
    dropped = "".join(
        line
        for line in text.splitlines(keepends=True)
        if not (line[:1].isdigit() and "KWS S " in line and f" run={n} " in line)
    )
    with pytest.raises(AssertionError, match=rf"run={n}: 0"):
        m2_run_end(dropped)


def test_m2_check_fails_without_the_window_s_lines():
    page = PAGE.read_text(encoding="utf-8")
    with pytest.raises(AssertionError, match=rf"run={RUN0}"):
        check_m2_quiet(page, "18:20:45.000 hello\n")


def _task13_edit(case: str) -> tuple[str, str]:
    m2 = _load_path(str(M2_LOG))
    early = _load_path(str(EARLY))
    result = _load_path(str(RESULT))
    info = _sessions()
    breakdown = result.breakdown
    fe_delta = breakdown["per_window_us"]["fe"] - early.breakdown["per_window_us"]["fe"]
    amount, word = us_change(fe_delta).split(f" {MICRO}s ")
    lat_delta = [later - earlier for earlier, later in zip(early.lat, result.lat)]
    percentiles = (
        f"P50 {commas(result.stats['lat_p50_us'])} / "
        f"P99 {commas(result.stats['lat_p99_us'])} / "
        f"max {commas(result.stats['lat_max_us'])} {MICRO}s"
    )
    edits = {
        "busy": (f"CPU busy {busy_pct(breakdown)} %", "CPU busy 0.00 %"),
        "inference": (f"inference {per(breakdown, 'inf')} {MICRO}s", f"inference 0.0 {MICRO}s"),
        "report": (f"report printing {per(breakdown, 'rep')} {MICRO}s", f"report printing 0.0 {MICRO}s"),
        "ratio": (f"({result.ratio} of the UART", "(0.000 of the UART"),
        "front end": (f"front end {per(breakdown, 'fe')} {MICRO}s", f"front end 0.0 {MICRO}s"),
        "rest": (f"rest {per(breakdown, 'rest')} {MICRO}s", f"rest 0.0 {MICRO}s"),
        "p50": (percentiles, percentiles.replace(f"P50 {commas(result.stats['lat_p50_us'])}", "P50 0", 1)),
        "39.1": (
            f"the front end {amount} {MICRO}s per window {word}",
            f"the front end 0.0 {MICRO}s per window {word}",
        ),
        "1 to 4": (
            f"last frame to result {span(lat_delta)} per window",
            f"last frame to result 9 to 9 {MICRO}s lower per window",
        ),
        "three sessions": (
            f"passed in each of {_count_word(info['n'])} sessions",
            "passed in each of nine sessions",
        ),
        "two on": (
            f"{_count_word(info['n_result'])} on `{_short_git(info['result_git'])}`",
            f"nine on `{_short_git(info['result_git'])}`",
        ),
        "earlier": (
            f"earlier on `{_short_git(info['other_git'])}`",
            "earlier on `0000000`",
        ),
        "checkout": (f"checkout `{_short_git(result.git)}`", "checkout `0000000`"),
        "m2": (f"M2's run (`{_short_git(m2.git)}`)", "M2's run (`0000000`)"),
        "windows": (
            f"{breakdown['windows']} windows after {RUN0} warm-up results",
            "0 windows after 0 warm-up results",
        ),
        "labels": (
            f"{result.labels.matches} of {result.labels.windows} labels match",
            "0 of 0 labels match",
        ),
        "checkbox": ("- [x] Convert the shipped INT8 model", "- [ ] Convert the shipped INT8 model"),
        "checkbox comparison": ("- [x] Same clip on CPU and NPU", "- [ ] Same clip on CPU and NPU"),
    }
    if case not in edits:
        raise AssertionError(case)
    return edits[case]


@pytest.mark.parametrize(
    "case",
    [
        "busy",
        "inference",
        "report",
        "ratio",
        "front end",
        "rest",
        "p50",
        "39.1",
        "1 to 4",
        "three sessions",
        "two on",
        "earlier",
        "checkout",
        "m2",
        "windows",
        "labels",
        "checkbox",
        "checkbox comparison",
    ],
)
def test_changed_task13_is_caught(case):
    plan = PLAN.read_text(encoding="utf-8")
    check_task13(plan)
    old, new = _task13_edit(case)
    changed = _edit(plan, old, new)
    with pytest.raises(AssertionError):
        check_task13(changed)


def test_paired_runs_and_documented_comparison():
    logs = sorted(M4.glob("2026-12-05T*-test_cpu_vs_npu.log"))
    assert len(logs) == 3
    for i, log in enumerate(logs):
        stem = log.name.partition("-test_cpu_vs_npu.log")[0]
        footer = read_text(M4 / f"{stem}-board-test-m4.log").splitlines()[-1]
        assert ("2 passed, 24 deselected" if i == 2 else "1 failed, 1 passed") in footer
        assert (M4 / f"{stem}-test_cpu_stage_timing.log").is_file()
    assert "flash init timed out" in read_text(logs[0])
    # The second flash separates the two post-reset streams in the accepted capture.
    cpu_text, npu_text = re.split(r"^# [\d:.]+ flash build/app-frdm-mcuboot-npu \(pyocd\)$",
                                  read_text(logs[-1]), flags=re.MULTILINE)
    cpu, npu = [parse_console(text.strip(), session_clock(logs[-1])) for text in (cpu_text, npu_text)]
    assert cpu.banner["model"] == "6d36665f" and npu.banner["model"] == "8322bf51"
    assert cpu.git == npu.git and not cpu.git.endswith("-dirty")
    assert cpu.banner["clip"] == npu.banner["clip"] == "9f9772db"
    page = PAGE.read_text().split("### Timer replay, windows 20–219")[1]
    for col, cap in enumerate((cpu, npu), start=1):
        stayed_zero(cap)
        b = cap.breakdown
        assert cap.labels.windows == b["windows"] == RUN1 - RUN0
        expected = {
            "Top-1 matches against expected clip outputs": f"{cap.labels.matches}/{cap.labels.windows}",
            "Last frame to result, P50 / P99 / max (µs)": " / ".join(commas(cap.stats[f"lat_{k}_us"])
                                                                     for k in ("p50", "p99", "max")),
            "CPU busy share": f"{busy_pct(b)}%",
            "Total CPU busy (µs) / wall (µs)": f"{commas(b['busy_us'])} / {commas(b['up_us'])}",
        }
        for label, key in (("Front end", "fe"), ("Inference call", "inf"),
                           ("Report thread", "rep"), ("Other CPU busy time", "rest")):
            expected[f"{label}, mean µs/window"] = per(b, key)
        for label, value in expected.items():
            assert table_cells(page, label)[col] == value
    agreement = sum(a["top"] == b["top"] for a, b in zip(cpu.recs, npu.recs, strict=True))
    count = len(cpu.recs)
    summary = f"{agreement}/{count} ({agreement / count:.1%})"
    assert summary in page
    assert f"top-1 agreement {agreement}/{count}" in npu_text

    def features(body: str) -> dict:
        tensors = {}
        for _, line in console_lines(body):
            record = device_record(line)
            if record and record[0] == "F":
                w = record[1]["w"]
                assert w not in tensors
                tensors[w] = record[1]["vals"]
        return tensors

    cpu_inputs = features(cpu_text.strip())
    assert cpu_inputs == features(npu_text.strip())
    mismatch_phases = {a["w"] % CLIP_WINDOWS for a, b in zip(cpu.recs, npu.recs, strict=True)
                       if a["top"] != b["top"]}
    assert {w % CLIP_WINDOWS for w in cpu_inputs} == mismatch_phases
    assert all(w >= RUN1 and len(t) == FE_COEFFS * FE_COLUMNS for w, t in cpu_inputs.items())
