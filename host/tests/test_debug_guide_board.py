"""docs/review/debug-episode-guide.md says which of its board commands were run on the board and what happened,
citing the logs in docs/results/debug-guide/. These checks tie those sentences to the logs:

- every log the guide cites is in docs/results/debug-guide/, and the directory's README lists every log there, in
  its file table and in its table of source SHA-256s;
- the conventions no longer say the board commands were never run;
- each board fact the guide states, with its figures, matches the log it cites: the `frdm` flash (clip address,
  programmer calls, V line), the screen log's `kwshost check`, the harness results, the manual VCOM trace, the
  attach that halted the application and let it run on after `detach`, the `west debug` failure and the working
  variant, the server's ports, the second connection and Ctrl-C, the hardware watchpoint and breakpoint counts, the
  watchpoint stop, the S-line spacing with the commit `dprintf` armed, the `run` rate under the conditional
  breakpoint, and the lost console characters (how often, and at which typing pace, which the README records).

Figures are recomputed from the logs (times are the UTC stamps the capture wrote on each line), so the negative tests
at the end can change a figure on the page or a line in a log and show that the check notices.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "review" / "debug-episode-guide.md"
LOGS = ROOT / "docs" / "results" / "debug-guide"
STAMP = r"(\d\d:\d\d:\d\d\.\d{3})"


@pytest.fixture(scope="module")
def guide() -> str:
    return GUIDE.read_text()


@pytest.fixture(scope="module")
def logs() -> dict:
    return {p.name: p.read_bytes().decode(errors="replace") for p in sorted(LOGS.glob("*.log"))}


@pytest.fixture(scope="module")
def readme() -> str:
    return (LOGS / "README.md").read_text()


def _flat(text: str) -> str:
    """The guide with its line wraps undone, so a phrase can be found wherever the paragraph breaks."""
    return " ".join(text.split())


def _sec(stamp: str) -> float:
    h, m, s = stamp.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def _step(steps: str, pattern: str) -> float:
    """Time of the first line of a *-steps.log that matches."""
    m = re.search(rf"^# {STAMP} .*{pattern}", steps, re.M)
    assert m, f"no step matching {pattern!r}"
    return _sec(m.group(1))


def _s_lines(console: str) -> list:
    """(time, run) of every S line in a timestamped console log."""
    return [(_sec(t), int(r)) for t, r in re.findall(rf"^{STAMP} KWS S rx=.* run=(\d+) ", console, re.M)]


# --- the checks ------------------------------------------------------------------------------------------------


def cited_problems(guide: str, names: set) -> list:
    cited = set(re.findall(r"`(?:docs/results/debug-guide/)?(\d\d[a-z]?-[\w.-]+\.log)`", guide))
    probs = [f"{c}: cited by the guide but not in docs/results/debug-guide" for c in sorted(cited - names)]
    if len(cited) < 20:
        probs.append(f"the guide cites only {len(cited)} board logs")
    return probs


def readme_problems(readme: str, names: set) -> list:
    listed = set(re.findall(r"`(\d\d[a-z]?-[\w.-]+\.log)`", readme.split("## The one change")[0]))
    hashed = set(re.findall(r"^\| `([\w.-]+\.log)` \| \d+ \| `[0-9a-f]{64}` \|$", readme, re.M))
    probs = [f"{n}: not in the README's file table" for n in sorted(names - listed)]
    probs += [f"{n}: in the README's file table but not in the directory" for n in sorted(listed - names)]
    probs += [f"{n}: no SHA-256 row in the README" for n in sorted(names - hashed)]
    probs += [f"{n}: SHA-256 row for a file not in the directory" for n in sorted(hashed - names)]
    return probs


def conventions_problems(guide: str) -> list:
    flat = _flat(guide)
    probs = []
    if "not yet been run on the board" in flat:
        probs.append("the conventions still say the board commands were not run")
    if "Each section says which of them were run on an FRDM-MCXN947" not in flat:
        probs.append("the conventions do not say where the board runs are recorded")
    return probs


def flash_problems(guide: str, logs: dict) -> list:
    flat, probs = _flat(guide), []
    calls = re.findall(r"^\+ (.*)$", logs["02-flash.log"], re.M)
    addr = re.search(r"wrote the clip at (0x[0-9a-f]+) and then the image, each in one programmer call", flat)
    if not addr:
        return ["the guide does not state the frdm flash"]
    if len(calls) != 2 or "timed out" in logs["02-flash.log"]:
        probs.append(f"02-flash.log: expected two programmer calls and no retry, got {len(calls)}")
    elif not (f"--base-address {addr.group(1)} app/audio/clip.bin" in calls[0]
              and "west flash -d build/app-frdm " in calls[1]):
        probs.append(f"02-flash.log: the calls are not the clip at {addr.group(1)} and then the frdm image")
    v = re.search(r"the image booted with `(slot=\S+ img=\S+)` and `(clip=\w+)` in its V line", flat)
    vline = re.search(r"KWS V \S+ git=324396779995 (slot=\S+ img=\S+) .* (clip=\w+)", logs["02-console.log"])
    if not v or not vline or v.groups() != vline.groups():
        probs.append(f"02-console.log: V line {vline and vline.groups()} does not match the guide {v and v.groups()}")
    return probs


def screen_problems(guide: str, logs: dict) -> list:
    probs = []
    m = re.search(r"counted as `restarts=(\d+)`", _flat(guide))
    got = re.search(r"restarts=(\d+)", logs["04-kwshost-check.log"])
    if not m or not got or m.group(1) != got.group(1) or "CHECK OK" not in logs["04-kwshost-check.log"]:
        probs.append(f"04-kwshost-check.log: restarts {got and got.group(1)}, guide {m and m.group(1)}")
    run = logs["04-run-before.log"]
    for text in ("KWS V ", "kws version", "kws stats"):
        if text not in run:
            probs.append(f"04-run-before.log: no {text!r}")
    return probs


def harness_problems(guide: str, logs: dict) -> list:
    flat, probs = _flat(guide), []
    m = re.search(r"The board command ran for this guide with (\d+) passed", flat)
    got = re.search(r"(\d+) passed", logs["05-board-test-m2.log"])
    if not m or not got or m.group(1) != got.group(1) or "failed" in logs["05-board-test-m2.log"]:
        probs.append(f"05-board-test-m2.log: {got and got.group(0)}, guide {m and m.group(1)} passed")
    if "The `--stream-transport vcom` run passed on the board" not in flat or not re.search(
            r"\b1 passed\b", logs["07h-board-test-m1.log"]) or "failed" in logs["07h-board-test-m1.log"]:
        probs.append("07h-board-test-m1.log: the vcom stream test did not pass")
    if "2x: sent" not in logs["07h-test_stream_2x.log"] or "final S line" not in logs["07h-test_stream_2x.log"]:
        probs.append("07h-test_stream_2x.log: no '2x: sent' note or final S line")
    return probs


def vcom_trace_problems(logs: dict) -> list:
    probs = []
    run = logs["07-run-before.log"]
    v, ready = run.find("KWS V "), run.find("KWS I stream=ready")
    if v < 0 or ready < v or not re.search(r"KWS R .*\n(?:.*\n)*KWS S ", run[ready:]):
        probs.append("07-run-before.log: no V line, then ready, then R and S lines")
    if not re.search(r"^sent frames=\d+ ", logs["07-send.log"], re.M):
        probs.append("07-send.log: no sent frames= count")
    gdb = logs["07-gdb.log"]
    stop = gdb.find("Program received signal SIGTRAP")
    if stop < 0 or "Continuing." not in gdb[stop:]:
        probs.append("07-gdb.log: no watch stop followed by a resume")
    if not re.search(r"server alive: yes; gdb alive: yes", logs["07-steps.log"]):
        probs.append("07-steps.log: the debugger did not keep the probe through the send")
    return probs


def attach_problems(guide: str, logs: dict) -> list:
    """08: attaching halted the application, and after `detach` it ran on. In the console log, the one pause of the
    R lines (0.1 s apart otherwise) is the halt, and the lines go on after it to the end of the capture."""
    m = re.search(r"the R lines, one every 0\.1 s, paused once for ([\d.]+) s and then went on to the end of the "
                  r"capture \(`08-console\.log`\)", _flat(guide))
    if not m:
        return ["the guide does not say what the console showed across the attach"]
    probs = []
    att = logs["08-attach.log"]
    if "Program received signal SIGTRAP" not in att and "stopped with signal SIGTRAP" not in att:
        probs.append("08-attach.log: the attach did not halt the core")
    if "[Inferior 1 (Remote target) detached]" not in att:
        probs.append("08-attach.log: no detach")
    times = [_sec(t) for t in re.findall(rf"^{STAMP} KWS R ", logs["08-console.log"], re.M)]
    gaps = [(b - a, b) for a, b in zip(times, times[1:])]
    pauses = [(g, b) for g, b in gaps if g > 0.5 or g < 0]
    if len(pauses) != 1 or f"{pauses[0][0]:.1f}" != m.group(1):
        probs.append(f"08-console.log: pauses {[round(g, 3) for g, _ in pauses]}, guide one of {m.group(1)} s")
    elif times[-1] - pauses[0][1] < 30:
        probs.append(f"08-console.log: R lines for only {times[-1] - pauses[0][1]:.1f} s after the pause")
    return probs


def west_debug_problems(guide: str, logs: dict) -> list:
    flat, probs = _flat(guide), []
    for phrase in ("`flash init failure`", "`Error finishing flash operation`"):
        if phrase not in flat or phrase.strip("`") not in logs["10-west-debug.log"]:
            probs.append(f"10-west-debug.log: {phrase} not in both the guide and the log")
    if "USAGE FAULT" not in logs["10-console.log"]:
        probs.append("10-console.log: no usage fault")
    if "Start address" not in logs["10b-west-debug.log"] or "z_arm_reset" not in logs["10b-west-debug.log"]:
        probs.append("10b-west-debug.log: the load did not finish or GDB did not stop in z_arm_reset")
    if "flash init failure" in logs["10b-west-debug.log"]:
        probs.append("10b-west-debug.log: the load failed")
    if "west debug -d build/app-frdm -r pyocd --tool-opt=-Oreset_type=hardware" not in logs["10b-steps.log"]:
        probs.append("10b-steps.log: not the command the guide gives")
    return probs


def server_problems(guide: str, logs: dict) -> list:
    flat, probs = _flat(guide), []
    srv = logs["11a-server1.log"]
    m = re.search(r"the server listened on (\d+) for core (\d) and on (\d+) for core (\d)", flat)
    for port, core in ((m.group(1), m.group(2)), (m.group(3), m.group(4))) if m else ():
        if f"GDB server listening on port {port} (core {core})" not in srv:
            probs.append(f"11a-server1.log: no listener on {port} for core {core}")
    if not m:
        probs.append("the guide does not give the server's ports")
    if "Connection timed out" not in logs["11a-gdb2.log"]:
        probs.append("11a-gdb2.log: the second connection did not time out")
    after = re.findall(r"after detach, listening: (.*)$", logs["11c-steps.log"] + logs["11d-steps.log"], re.M)
    if len(after) != 4 or any("3333" in a or "3334" not in a for a in after):
        probs.append(f"11c/11d-steps.log: after detach the listeners were {after}")
    exits = [float(s) for s in re.findall(r"server exited ([\d.]+) s after Ctrl-C",
                                          logs["11c-steps.log"] + logs["11d-steps.log"])]
    limit = re.search(r"Ctrl-C in the server's terminal ended it within ([\d.]+) s", flat)
    if len(exits) != 4 or not limit or max(exits) > float(limit.group(1)):
        probs.append(f"11c/11d-steps.log: Ctrl-C exits {exits}, guide {limit and limit.group(1)} s")
    return probs


def hardware_problems(guide: str, logs: dict) -> list:
    flat, probs = _flat(guide), []
    m = re.search(r"pyOCD reports (\d+) hardware watchpoints and (\d+) hardware breakpoints for each core", flat)
    srv = logs["12b-server.log"]
    if not m:
        return ["the guide does not give the hardware counts"]
    if re.findall(r" I (\d+) hardware watchpoints ", srv) != [m.group(1)] * 2:
        probs.append(f"12b-server.log: watchpoint counts {re.findall(r' I (\d+) hardware watchpoints ', srv)}")
    if re.findall(r" I (\d+) hardware breakpoints,", srv) != [m.group(2)] * 2:
        probs.append(f"12b-server.log: breakpoint counts {re.findall(r' I (\d+) hardware breakpoints,', srv)}")
    gdb = logs["12b-gdb.log"]
    n_set = len(re.findall(r"^\(gdb\) Hardware watchpoint \d+: ", gdb.split("Continuing.")[0], re.M))
    if "With six watchpoints set" not in flat or n_set != 6:
        probs.append(f"12b-gdb.log: {n_set} watchpoints set before the first continue")
    for w in re.findall(r'"Could not insert hardware watchpoint (\d+)"', flat) or ["?"]:
        if f"Could not insert hardware watchpoint {w}." not in gdb:
            probs.append(f"12b-gdb.log: no 'Could not insert hardware watchpoint {w}.'")
    for name in ("12a-gdb.log", "12b-gdb.log", "07-gdb.log"):
        if "Program received signal SIGTRAP" not in logs[name] or "Old value" in logs[name]:
            probs.append(f"{name}: a watchpoint stop is not a SIGTRAP without Old value")
    return probs


def dprintf_spacing_problems(guide: str, logs: dict) -> list:
    """S-line spacing in 12a-try2-console.log while the commit dprintf was armed: from the first `continue` to the
    `delete` in 12a-try2-steps.log."""
    m = re.search(r"the S lines, one a second without the debugger, came ([\d.]+) to ([\d.]+) s apart", _flat(guide))
    if not m:
        return ["the guide does not give the S-line spacing under the dprintf"]
    steps = logs["12a-try2-steps.log"]
    start, end = _step(steps, "gdb< continue"), _step(steps, "gdb< delete")
    times = [t for t, _ in _s_lines(logs["12a-try2-console.log"]) if start < t < end]
    gaps = [b - a for a, b in zip(times, times[1:])]
    got = (f"{min(gaps):.1f}", f"{max(gaps):.1f}") if len(gaps) >= 10 else None
    return [] if got == m.groups() else [f"12a-try2-console.log: S lines {got} s apart, guide {m.groups()}"]


def conditional_rate_problems(guide: str, logs: dict) -> list:
    m = re.search(r"the S lines' `run` went from (\d+) to (\d+) in ([\d.]+) s, against (\d+) windows a second before "
                  r"arming it and after the detach", _flat(guide))
    if not m:
        return ["the guide does not give the run rate under the conditional breakpoint"]
    steps, s = logs["12c-steps.log"], _s_lines(logs["12c-console.log"])
    armed = (_step(steps, "conditional breakpoint armed"), _step(steps, "SIGINT to gdb"))
    before = (_step(steps, "untraced interval"), _step(steps, "server: west debugserver"))
    after = (_step(steps, "gdb ended"), _step(steps, "part c end"))
    probs = []
    at = {r: t for t, r in s if armed[0] < t < armed[1]}
    a, b = int(m.group(1)), int(m.group(2))
    if a not in at or b not in at or f"{at[b] - at[a]:.1f}" != m.group(3):
        probs.append(f"12c-console.log: run {a} and {b} while armed: {at}")

    def rate(lo, hi):
        w = [(t, r) for t, r in s if lo < t < hi]
        return (w[-1][1] - w[0][1]) / (w[-1][0] - w[0][0])
    for name, span in (("before", before), ("after", after)):
        if round(rate(*span)) != int(m.group(4)):
            probs.append(f"12c-console.log: {rate(*span):.2f} windows a second {name}")
    return probs


COUNT = {"once": 1, "twice": 2, "three times": 3}


def typing_problems(guide: str, logs: dict) -> list:
    m = re.search(r"the command reached the shell (once|twice|three times) with letters of `inject` missing",
                  _flat(guide))
    if not m:
        return ["the guide does not mention the lost characters"]
    bad = re.findall(rf"^{STAMP} kws inje(?!ct)", logs["12a-try2-console.log"], re.M)
    good = re.search(r"kws: inject 250 ms", logs["12a-console.log"])
    if len(bad) != COUNT[m.group(1)] or not good:
        return [f"12a-try2/12a console: {len(bad)} truncated commands (guide {m.group(1)}), accepted: {bool(good)}"]
    return []


def pace_problems(guide: str, readme: str) -> list:
    """The typing paces the guide gives for the lost and the accepted command are the ones the README records for
    12a-try2 and 12a."""
    m = re.search(r"sent at one character every ([\d.]+ m?s), the command reached the shell .* sent at one character "
                  r"every ([\d.]+ m?s), it was taken", _flat(guide))
    if not m:
        return ["the guide does not give the typing paces"]
    rows = {r.group(1): r.group(2) for r in re.finditer(r"^\| `(12a(?:-try2)?)-steps\.log`.*?one character every "
                                                         r"([\d.]+ m?s)", readme, re.M)}
    want = {"12a-try2": m.group(1), "12a": m.group(2)}
    return [] if rows == want else [f"README paces {rows}, guide {want}"]


FACTS = (flash_problems, screen_problems, harness_problems, attach_problems, west_debug_problems, server_problems,
         hardware_problems, dprintf_spacing_problems, conditional_rate_problems, typing_problems)


def fact_problems(guide: str, logs: dict) -> list:
    return [p for f in FACTS for p in f(guide, logs)] + vcom_trace_problems(logs)


# --- the guide and logs as they are ----------------------------------------------------------------------------


def test_cited_logs_exist(guide, logs):
    assert not cited_problems(guide, set(logs)), cited_problems(guide, set(logs))


def test_readme_lists_every_log(readme, logs):
    assert not readme_problems(readme, set(logs)), readme_problems(readme, set(logs))


def test_conventions_say_what_ran(guide):
    assert not conventions_problems(guide), conventions_problems(guide)


def test_board_facts_match_their_logs(guide, logs):
    assert not fact_problems(guide, logs), fact_problems(guide, logs)


def test_typing_paces_match_the_readme(guide, readme):
    assert not pace_problems(guide, readme), pace_problems(guide, readme)


# --- each check catches what it is for -------------------------------------------------------------------------


def _swap(text: str, old: str, new: str) -> str:
    """Replace every occurrence of `old`; a space in `old` also matches a line wrap of the page."""
    out, n = re.subn(r"\s+".join(re.escape(w) for w in old.split(" ")), lambda _: new, text)
    assert n, f"mutation target {old!r} not in the text"
    return out


@pytest.mark.parametrize("old, new", [
    ("at 0x194000 and then", "at 0x195000 and then"),
    ("`slot=-1 img=none`", "`slot=0 img=none`"),
    ("`restarts=1`", "`restarts=0`"),
    ("with 4 passed", "with 5 passed"),
    ("`Error finishing flash operation`", "`Error finishing flash`"),
    ("listened on 3333 for core 0", "listened on 3333 for core 1"),
    ("ended it within 0.3 s", "ended it within 0.1 s"),
    ("pyOCD reports 4 hardware watchpoints", "pyOCD reports 6 hardware watchpoints"),
    ("8 hardware breakpoints for each core", "6 hardware breakpoints for each core"),
    ('"Could not insert hardware watchpoint 3"', '"Could not insert hardware watchpoint 4"'),
    ("came 6.0 to 7.2 s apart", "came 6.4 to 6.8 s apart"),
    ("went from 440 to 470 in 18.9 s", "went from 440 to 470 in 15.0 s"),
    ("went from 440 to 470", "went from 430 to 470"),
    ("against 10 windows a second", "against 9 windows a second"),
    ("paused once for 1.0 s", "paused once for 2.0 s"),
    ("reached the shell twice", "reached the shell once"),
])
def test_a_changed_figure_on_the_page_is_caught(guide, logs, old, new):
    assert fact_problems(_swap(guide, old, new), logs)


@pytest.mark.parametrize("name, old, new", [
    ("02-flash.log", "--base-address 0x194000", "--base-address 0x196000"),
    ("02-flash.log", "+ timeout 600 west flash", "# flash init timed out: call 2 of 3\n+ timeout 600 west flash"),
    ("04-kwshost-check.log", "restarts=1", "restarts=2"),
    ("05-board-test-m2.log", "4 passed", "3 passed, 1 failed"),
    ("07h-board-test-m1.log", "1 passed", "1 failed"),
    ("07-send.log", "sent frames=", "sent="),
    ("07-steps.log", "gdb alive: yes", "gdb alive: no"),
    ("10-west-debug.log", "flash init failure", "flash init ok"),
    ("10-console.log", "USAGE FAULT", "BUS FAULT"),
    ("10b-west-debug.log", "Start address", "Load failed at"),
    ("11a-gdb2.log", "Connection timed out", "Remote debugging using :3333"),
    ("11c-steps.log", "server exited 0.3 s after Ctrl-C", "server exited 2.5 s after Ctrl-C"),
    ("11d-steps.log", "after detach, listening: 3334 4445", "after detach, listening: 3333 3334 4445"),
    ("12b-server.log", "4 hardware watchpoints", "2 hardware watchpoints"),
    ("12b-gdb.log", "Could not insert hardware watchpoint 3.", "Could not insert hardware watchpoint 5."),
    ("12a-gdb.log", "Program received signal SIGTRAP", "Hardware watchpoint 3: lost_seq\n\nOld value = 0"),
    ("12c-console.log", " run=470 ", " run=475 "),
    ("12a-try2-console.log", " kws inje 250", " kws inject 250"),
    ("12a-try2-console.log", " kws inje 250", " kws inje 250\n03:03:59.000 kws inje 250"),
    ("08-attach.log", "[Inferior 1 (Remote target) detached]", "Remote connection closed"),
    ("08-console.log", "02:56:30.", "02:56:32."),
    ("08-console.log", "02:56:5", "02:55:5"),
])
def test_a_changed_log_is_caught(guide, logs, name, old, new):
    bad = dict(logs)
    bad[name] = _swap(logs[name], old, new)
    assert fact_problems(guide, bad)


@pytest.mark.parametrize("old, new", [("one character every 5 ms", "one character every 50 ms"),
                                      ("one character every 0.3 s", "one character every 0.1 s")])
def test_a_changed_typing_pace_is_caught(guide, readme, old, new):
    assert pace_problems(_swap(guide, old, new), readme)
    assert pace_problems(guide, _swap(readme, old, new))


def test_a_missing_cited_log_is_caught(guide, logs):
    names = set(logs) - {"10b-west-debug.log"}
    assert any("10b-west-debug.log" in p for p in cited_problems(guide, names))


def test_an_unlisted_log_is_caught(readme, logs):
    assert readme_problems(readme, set(logs) | {"13-extra.log"})


def test_the_old_conventions_sentence_is_caught(guide):
    old = re.sub(r"Each\s+section\s+says\s+which\s+of\s+them\s+were\s+run\s+on\s+an\s+FRDM-MCXN947",
                 "they have not yet been run on the board for this guide", guide)
    assert old != guide and conventions_problems(old)
