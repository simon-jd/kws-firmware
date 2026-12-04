"""Checks shared by the milestone tests: accounting invariants and labels vs expected_results.csv.

Also the pure recovery measurements: overload recovery from R lines (device time) and reboot
recovery from host-timed console lines.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass

from kwsboard import KWS_STATS_EVERY, ROOT, record  # noqa: F401  (ROOT: puts host/ on sys.path via conftest)
from kwshost.compare import compare
from kwshost.constants import SCORE_TOL, STRIDE_FRAMES
from kwshost.results import latency_stats, parse_lines, percentile
from kwshost.seqcheck import check_accounting, check_log, settled

STRIDE = STRIDE_FRAMES


def invariants(s: dict, transport: bool = False, recovered: bool = True, final: bool = False) -> list[str]:
    """Accounting for one S snapshot. The rules live in kwshost.seqcheck.

    Identity, lost <= drop on the timer path, and rep_lost == 0 when recovered. `final` adds
    the final-line rules (on the timer path: lost >= drop, at any lvl). Pass it only for a
    line that is settled (kwshost.seqcheck.settled against the S line before it, as
    `recovered` and `settled_last` check): mid-run the ring can drain before the frame after
    the last drop has arrived, and frames still queued may include it.
    """
    return check_accounting(
        s,
        path="stream" if transport else "timer",
        final=final,
        report_lost=recovered,
        settled=final,
    )


def recovered(prev: dict, s: dict) -> bool:
    """`s` shows a drained backlog: at most one stride queued, and no new miss or drop since `prev`.

    `prev` is the S line read before `s`. More frames were received between the two than
    `s` has queued (kwshost.seqcheck.settled), so `s` is settled and takes the final-line rules.
    """
    return s["lvl"] <= STRIDE and s["miss"] == prev["miss"] and settled(prev, s)


def s_lines(lines) -> list[dict]:
    """Every KWS S line in a list of console lines."""
    return parse_lines(lines).s


def settled_last(lines) -> bool:
    """True when the last S line in `lines` is settled against the S line before it (adjacent S lines)."""
    s = s_lines(lines)
    return len(s) >= 2 and settled(s[-2], s[-1])


def invariants_all(lines, transport: bool = False, recovered: bool = True) -> list[str]:
    """The same per-line rules as invariants, on every S line. Not the final-line rules."""
    path = "stream" if transport else "timer"
    return check_log(s_lines(lines), path, last_is_final=False, report_lost=recovered)


def report_errors(lines, s: dict, requested: int = 0) -> list[str]:
    """Every message the device posted since its last boot is on the console or counted in rep_lost.

    `s` is the final S line (the last message posted). The inference thread posts one message per run window (`run`
    counts them: a result, or a failure message that is not printed when the inference fails), an S message after
    every KWS_STATS_EVERY-th window and one per `kws stats` (`requested`); the report thread prints them, and a
    message for which no queue slot freed within KWS_REPORT_WAIT_MS is counted in rep_lost. The R and S lines after
    the last V line plus rep_lost must make up exactly the messages posted, so no result goes missing uncounted even
    when the report thread falls behind; a run with a failed inference also fails this check.
    """
    start = max((i for i, line in enumerate(lines) if record(line, "V") is not None), default=-1) + 1
    log = parse_lines(lines[start:])
    posted = s["run"] + s["run"] // KWS_STATS_EVERY + requested
    printed = len(log.r) + len(log.s)
    if printed + s["rep_lost"] == posted:
        return []
    return [f"{len(log.r)} R + {len(log.s)} S lines printed + rep_lost {s['rep_lost']} = {printed + s['rep_lost']}, "
            f"but {posted} messages were posted (run {s['run']}, one S per {KWS_STATS_EVERY} results, "
            f"{requested} requested)"]


def labels(lines: list[str], expected: list[dict]) -> tuple[object, list[str]]:
    c = compare(lines, expected)
    err = []
    if c.windows == 0:
        err.append("no comparable result windows")
    if c.mismatches:
        err.append(f"{len(c.mismatches)} label mismatches, first {sorted(c.mismatches)[:5]}")
    if c.seq_errors:
        err.append(f"{c.seq_errors} windows whose seq does not match w")
    if c.max_score_diff > SCORE_TOL:
        err.append(f"score differs by {c.max_score_diff} > {SCORE_TOL}")
    return c, err


def timing(lines: list[str]) -> dict:
    return latency_stats(parse_lines(lines).r)


# One reply line of the Zephyr kernel shell's `kernel thread stacks`: "<addr> <name, padded> (real size N):
# unused U  usage X / N (P %)". The interrupt stack comes last, named "IRQ 00".
_STACK_LINE = re.compile(
    r"0x[0-9a-fA-F]+ (?P<name>\S.*?)\s*\(real size\s+(?P<size>\d+)\):\s*unused\s+(?P<unused>\d+)"
    r"\s+usage\s+(?P<used>\d+)\s*/\s*(?P<size2>\d+)\s+\("
)


def stack_usage(lines) -> dict[str, dict]:
    """Thread name -> {size, unused, used} in bytes, from `kernel thread stacks` reply lines.

    unused is the stack's watermark: bytes never written since boot (CONFIG_INIT_STACKS fills a stack with a known
    pattern, k_thread_stack_space_get counts what is left of it). A line whose numbers do not add up (other output
    mixed into it) is left out. A later line for the same name replaces an earlier one.
    """
    got: dict[str, dict] = {}
    for line in lines:
        m = _STACK_LINE.search(line)
        if m is None:
            continue
        size, unused, used = int(m["size"]), int(m["unused"]), int(m["used"])
        if int(m["size2"]) != size or used + unused != size:
            continue
        got[m["name"]] = {"size": size, "unused": unused, "used": used}
    return got


def read_stacks(con, names, tries: int = 5, wait: float = 10.0) -> dict[str, dict]:
    """Ask `kernel thread stacks` until every stack in `names` has a clean line, at most `tries` times.

    The report thread prints R and S lines while the shell prints the reply, so a reply line can be cut by one (the
    two share the UART). A cut line is not taken (stack_usage). Each request waits up to `wait` seconds for the
    interrupt stack's line, which comes last, then half a second more. A later reading replaces an earlier one: a
    watermark only falls, so the newest is still a watermark of this boot.
    """
    stacks: dict[str, dict] = {}
    for _ in range(tries):
        start = len(con.lines)
        con.command("kernel thread stacks")
        try:
            con.read_until(lambda l: "IRQ 00" in l and "real size" in l, timeout=wait)
        except TimeoutError:
            pass
        con.collect(min(0.5, wait))
        stacks.update(stack_usage(con.lines[start:]))
        if all(n in stacks for n in names):
            break
    return stacks


def stack_errors(stacks: dict[str, dict], names) -> list[str]:
    """Every name in `names` has a stack line, and no stack (listed or not) has run out (unused 0)."""
    errs = [f"no stack line for {n}" for n in names if n not in stacks]
    for name, st in stacks.items():
        if st["unused"] == 0:
            errs.append(f"{name}: no unused stack left ({st['used']} of {st['size']} B used)")
    return errs


# Ten windows without a miss confirm that the backlog has drained, not one quiet sample.
_RECOVERY_WINDOWS = 10
# inf_us is back when it is at or below the pre-inject p50 plus 20 %.
_INF_OVER_BASE = 1.2


def _us_delta(later, earlier) -> int:
    """`later - earlier` in microseconds, uint32 wrap-safe (same rule as latency_stats)."""
    return (int(later) - int(earlier)) & 0xFFFFFFFF


@dataclass(frozen=True)
class RecoveryBaseline:
    """R lines from before `kws inject`: inf_us nearest-rank p50."""

    inf_p50_us: int


@dataclass(frozen=True)
class OverloadRecovery:
    """Device-time recovery. `recovery_ms` is `(t_recovered - t_effect) / 1000`."""

    t_effect: int
    t_recovered: int
    recovery_ms: float


@dataclass(frozen=True)
class RebootTimes:
    """Host seconds from the reboot action to the V line and the decided U line.

    `banner_requested` / `verdict_requested`: a `kws version` / `kws selftest` request went out
    between the action and that line, so the line may be the reply (the boot banner or the
    spontaneous verdict printed before the console was reopened). The time is then an upper bound.

    `action_s`: the action was a call that took this long (a reset through the probe), and the
    reboot started somewhere inside it. Both times count from the call's start, so they are
    upper bounds; minus `action_s` they are lower bounds. None when the action is one instant.
    """

    banner_s: float
    verdict_s: float
    banner_requested: bool = False
    verdict_requested: bool = False
    action_s: float | None = None


def r_baseline(records: list[dict]) -> RecoveryBaseline | None:
    """Baseline of the R lines read before `kws inject <ms>`.

    inf_us p50 is the nearest-rank percentile (an observed value). None when there
    is no R line.
    """
    if not records:
        return None
    inf = [int(r["inf_us"]) for r in records]
    return RecoveryBaseline(inf_p50_us=percentile(inf, 50))


def overload_recovery(r_records, inject0_index, baseline) -> OverloadRecovery | None:
    """Device-time overload recovery from R lines after `kws inject 0` (plan Task 11).

    Task 11 measures from `inject 0` until the backlog is at most one stride and no
    more windows miss. On the R lines:
    - t_effect, when `inject 0` took effect: the t_res of the first R line at or after
      `inject0_index` (the first R record at or after the command was sent) whose
      inf_us is back at or below the `baseline` p50 plus 20 %. `baseline` is `r_baseline`
      of the R lines from before `kws inject <ms>`.
    - t_recovered: the t_res of the first R line at or after t_effect from which the
      next 10 R lines (that line included) all have miss=0. miss=0 is a result within
      KWS_DEADLINE_US (one stride) of its window's last frame, so at most one stride
      of frames had queued behind it: the backlog condition holds with it. Ten windows
      stand for "no more", since the run is finite. Latency still above the
      pre-inject level does not delay t_recovered.
    recovery_ms is (t_recovered - t_effect) / 1000, uint32 wrap-safe. None when that
    run never appears.
    """
    if baseline is None:
        return None
    start = max(0, int(inject0_index))
    if start >= len(r_records):
        return None
    inf_limit = baseline.inf_p50_us * _INF_OVER_BASE
    effect = None
    for i in range(start, len(r_records)):
        if r_records[i]["inf_us"] <= inf_limit:
            effect = i
            break
    if effect is None:
        return None
    t_effect = int(r_records[effect]["t_res"])
    last = len(r_records) - _RECOVERY_WINDOWS
    for i in range(effect, last + 1):
        if all(r["miss"] == 0 for r in r_records[i:i + _RECOVERY_WINDOWS]):
            t_recovered = int(r_records[i]["t_res"])
            return OverloadRecovery(
                t_effect=t_effect,
                t_recovered=t_recovered,
                recovery_ms=_us_delta(t_recovered, t_effect) / 1000.0,
            )
    return None


def recovery_failure(r_records, n: int = 5) -> str:
    """The board test fails with this when overload_recovery returns None.

    The last R records are named so the log shows how far the drain got.
    """
    tail = list(r_records[-n:])
    if not tail:
        return "no overload recovery: no R lines"
    parts = []
    for r in tail:
        lat = _us_delta(r["t_res"], r["t_last"])
        parts.append(
            f"w={r['w']} inf_us={r['inf_us']} miss={r['miss']} lat_us={lat} t_res={r['t_res']}"
        )
    return f"no overload recovery ({len(r_records)} R lines); last R: " + "; ".join(parts)


def reboot_times(t_action: float, timed_lines, requests=(), action_done: float | None = None) -> RebootTimes | None:
    """Host seconds from `t_action` to the next V line and the next decided U line.

    `action_done`: the host time the action's call returned, when the action is a call that
    takes time (RebootTimes.action_s).

    `timed_lines` is `(host_time, line)` in arrival order. Lines at or before
    `t_action` belong to the previous boot. A U line with st=running is not a
    verdict. `requests` is `(host_time, command)` as Console.requests records
    them: a `kws version` (`kws selftest`) sent after `t_action` and before the
    V (U) line marks that time as an upper bound. None when the banner or the
    verdict is missing.
    """
    banner_at = None
    verdict_at = None
    for t, line in timed_lines:
        if t <= t_action:
            continue
        if banner_at is None and record(line, "V") is not None:
            banner_at = t
        if verdict_at is None:
            u = record(line, "U")
            if u is not None and u["st"] != "running":
                verdict_at = t
        if banner_at is not None and verdict_at is not None:
            break
    if banner_at is None or verdict_at is None:
        return None

    def requested(cmd: str, arrived: float) -> bool:
        return any(c == cmd and t_action < t < arrived for t, c in requests)

    return RebootTimes(
        banner_s=banner_at - t_action,
        verdict_s=verdict_at - t_action,
        banner_requested=requested("kws version", banner_at),
        verdict_requested=requested("kws selftest", verdict_at),
        action_s=None if action_done is None else action_done - t_action,
    )


def reboot_note(label: str, got: RebootTimes) -> str:
    """The board-log note for one reboot: `<=` marks an upper bound (see RebootTimes)."""
    span = got.action_s is not None
    banner = f"banner_s{'<=' if got.banner_requested or span else '='}{got.banner_s:.3f}"
    verdict = f"verdict_s{'<=' if got.verdict_requested or span else '='}{got.verdict_s:.3f}"
    call = f" reset_call_s={got.action_s:.3f}" if span else ""
    return f"reboot {label}: {banner} {verdict}{call}"


# A flash operation of the running image (an SMP upload or erase, the self-test's confirm) or MCUboot's swap before
# it must not change how long one inference takes. The median inf_us after it may differ from the one before by at
# most INF_CHANGE_TOL (relative); the board's run-to-run spread is about 0.03 % (docs/results/m2.md).
INF_CHANGE_TOL = 0.02


def inference_us(lines) -> list[int]:
    """inf_us of every R line in `lines`."""
    return [r["inf_us"] for r in parse_lines(lines).r]


def inference_change(before: list[int], after: list[int], n: int = 5, tol: float = INF_CHANGE_TOL) -> str | None:
    """None when both lists hold at least `n` values and their medians differ by at most `tol` of the first;
    otherwise what is wrong."""
    if len(before) < n or len(after) < n:
        return f"too few R lines to compare inference time: {len(before)} before, {len(after)} after (need {n})"
    b, a = statistics.median(before), statistics.median(after)
    if abs(a - b) > tol * b:
        return f"inference time changed: median inf_us {b:g} before, {a:g} after ({a / b:.2f}x)"
    return None


# MCUboot's log lines (INF level, on the console) around an image swap.
SWAP_START = "Starting swap using offset algorithm."
MCUBOOT_JUMP = "Jumping to the first image slot"


@dataclass(frozen=True)
class SwapCut:
    """A probe reset that landed inside an MCUboot swap, from host-timed console lines.

    `swap_s`: host time of the swap's start line; `boot_s`: of the next boot's first line (the reset's boot);
    `resumed`: that boot printed the swap start line again before it jumped to the image; `jump_s`: host time
    of its jump line; `boots`: how many boots there were from the cut boot to the jump (1 unless MCUboot itself
    rebooted in between).
    """

    swap_s: float
    boot_s: float
    resumed: bool
    jump_s: float
    boots: int


def swap_cut(timed_lines) -> SwapCut | str:
    """Did a reset cut the first swap in `timed_lines` ((host time, line) pairs)? A SwapCut, or why not.

    Cut means: after the swap start line, the next line is a boot's first line with no jump line in between
    (an uninterrupted swap ends with the jump), and a later boot jumps to the image.
    """
    lines = list(timed_lines)
    start = next((i for i, (_t, l) in enumerate(lines) if SWAP_START in l), None)
    if start is None:
        return "no swap start line"
    nxt = next((i for i in range(start + 1, len(lines)) if "*** Booting MCUboot" in lines[i][1] or MCUBOOT_JUMP in lines[i][1]),
               None)
    if nxt is None:
        return "no boot and no jump after the swap start"
    if MCUBOOT_JUMP in lines[nxt][1]:
        return f"the swap finished (jump line {lines[nxt][0] - lines[start][0]:.3f} s after its start) before a reset"
    jump = next((i for i in range(nxt, len(lines)) if MCUBOOT_JUMP in lines[i][1]), None)
    if jump is None:
        return "no jump to the image after the cut"
    resumed = any(SWAP_START in l for _t, l in lines[nxt:jump])
    boots = sum(1 for _t, l in lines[nxt:jump] if "*** Booting MCUboot" in l)
    return SwapCut(lines[start][0], lines[nxt][0], resumed, lines[jump][0], boots)
