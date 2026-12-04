"""Check the Step 3 regression table in docs/review/refactor.md against its logs.

The section "Step 3: regression and remeasured numbers" names the logs in
``docs/results/refactor/`` and records one result row per step. Every figure below
is parsed from that row and compared with the step log: host pytest, the fast
ztest twister run, ``ci.sh twister``, ``ci.sh ml``, the QEMU board self-test, and
the ``build.sh`` targets named just above the table. The regress summary must
repeat those result lines, its ``head=`` commit's first 7 hex digits must be the
refactor-summary commit in ``docs/results/footprint/README.md``, and its closing
lines must include ``regress rc=0``. The regress log's first line contains
`` dirty=0`` and its one line starting with ``# end `` ends with `` dirty=0``.
Step 3 contains "The worktree had no changes after the run" exactly once. The
results paragraph contains ``[`docs/results/refactor/`](../results/refactor/)``
exactly once. The logs named in the results paragraph must be exactly the files in
the directory, and none of those files may contain ``/home/``. Twister logs are
read as UTF-8 and CR is stripped so a progress line does not break ``re.M``
anchors. Nothing is built or written.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "docs" / "review" / "refactor.md"
README = ROOT / "docs" / "results" / "footprint" / "README.md"
LOG_DIR = ROOT / "docs" / "results" / "refactor"

# Step-log suffix inside the stamp the results paragraph gives the regress log.
_ROLE_SUFFIX = {
    "regress": "-regress.log",
    "host": "-ci-host.log",
    "ztest": "-ci-fast-ztest.log",
    "twister": "-ci-twister.log",
    "ml": "-ci-ml.log",
    "board": "-board-selftest.log",
}

_HOST = re.compile(r"^(\d+) passed in [\d.]+s$", re.M)
_CFG = re.compile(
    r"^INFO\s+- (\d+) of (\d+) executed test configurations passed "
    r"\([^)\n]*\), (\d+) built \(not run\), (\d+) failed, (\d+) errored\b.*$",
    re.M,
)
_CASES = re.compile(r"^INFO\s+- (\d+) of (\d+) executed test cases passed\b.*$", re.M)
_PYTEST_SKIP = re.compile(r"^(?:=+\s*)?(\d+) passed, (\d+) skipped\b.*$", re.M)
_RESULTS_LINK = "[`docs/results/refactor/`](../results/refactor/)"
_CLEAN_TREE = "The worktree had no changes after the run"


def read_log(path: Path) -> str:
    """UTF-8 with ``newline=""`` so CR is kept, then drop CR so ``^`` / ``$`` see logical lines."""
    with path.open(encoding="utf-8", newline="") as handle:
        return handle.read().replace("\r", "")


def one(pattern: re.Pattern, text: str, what: str) -> re.Match:
    found = list(pattern.finditer(text))
    if len(found) != 1:
        raise AssertionError(f"{what}: {len(found)} matches, expected 1")
    return found[0]


def step3(text: str) -> str:
    found = re.findall(
        r"^## Step 3: regression and remeasured numbers\n(.*?)(?=^## )",
        text,
        re.M | re.S,
    )
    if len(found) != 1:
        raise AssertionError(f"Step 3 section: {len(found)} matches, expected 1")
    return found[0]


def results_paragraph(section: str) -> str:
    starts = list(
        re.finditer(r"^Results \(2026-12-02, tree of `h2: refactor summary`", section, re.M)
    )
    if len(starts) != 1:
        raise AssertionError(f"results paragraph: {len(starts)} matches, expected 1")
    paragraph = re.split(r"\n\s*\n", section[starts[0].start() :], maxsplit=1)[0]
    found = paragraph.count(_RESULTS_LINK)
    if found != 1:
        raise AssertionError(f"results directory link: {found} matches, expected 1")
    return paragraph


def named_logs(section: str) -> set[str]:
    """Filenames the results paragraph names: the regress log, and each ``…-<name>.log``."""
    paragraph = results_paragraph(section)
    full = re.findall(r"`(\d{4}-\d{2}-\d{2}T\d{6}Z)-regress\.log`", paragraph)
    if len(full) != 1:
        raise AssertionError(f"regress log name in the results paragraph: {full}")
    stamp = full[0]
    # The paragraph writes U+2026, not three dots: `…-ci-host.log`.
    abbrevs = re.findall("`\u2026-([^`/]+\\.log)`", paragraph)
    if not abbrevs:
        raise AssertionError("results paragraph names no …-<name>.log step logs")
    if len(abbrevs) != len(set(abbrevs)):
        raise AssertionError(f"repeated step log: {abbrevs}")
    names = {f"{stamp}-regress.log"}
    names.update(f"{stamp}-{rest}" for rest in abbrevs)
    if len(names) != 1 + len(abbrevs):
        raise AssertionError(f"log names collapsed: {sorted(names)}")
    return names


def log_text(names: set[str], role: str) -> str:
    suffix = _ROLE_SUFFIX[role]
    hits = sorted(name for name in names if name.endswith(suffix))
    if len(hits) != 1:
        raise AssertionError(f"{role} log ({suffix}): {hits}")
    path = LOG_DIR / hits[0]
    if not path.is_file():
        raise AssertionError(f"missing {hits[0]}")
    return read_log(path)


def load(page: str) -> dict[str, str]:
    names = named_logs(step3(page))
    return {role: log_text(names, role) for role in _ROLE_SUFFIX}


def result_cell(section: str, step: str) -> str:
    found = re.findall(r"^\| " + step + r" \| (.+?) \|[ \t]*$", section, re.M)
    if len(found) != 1:
        raise AssertionError(f"table row {step}: {len(found)} matches, expected 1")
    return found[0]


def _final_line(text: str, what: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise AssertionError(f"{what} is empty")
    return lines[-1]


def section_body(text: str, title: str) -> str:
    bodies = []
    for part in re.split(r"(?=^== )", text, flags=re.M):
        head = part.split("\n", 1)[0]
        if re.match(re.escape(title) + r"(?:$|\s)", head):
            bodies.append(part)
    if len(bodies) != 1:
        raise AssertionError(f"section {title!r}: {len(bodies)} matches, expected 1")
    return bodies[0]


def _agree(pattern: re.Pattern, step_log: str, summary: str, what: str, *, final: bool) -> re.Match:
    step_match = one(pattern, step_log, f"{what} step log")
    if final and _final_line(step_log, what) != step_match.group(0):
        raise AssertionError(f"{what} is not the final line of the step log")
    summary_match = one(pattern, summary, f"{what} regress summary")
    if step_match.group(0) != summary_match.group(0):
        raise AssertionError(
            f"{what} disagrees: {step_match.group(0)!r} != {summary_match.group(0)!r}"
        )
    return step_match


def check_host(page: str, host_log: str) -> None:
    cell = result_cell(step3(page), r"`ci\.sh fast`")
    page_n = int(one(re.compile(r"host tests (\d+) passed"), cell, "host tests").group(1))
    log_match = one(_HOST, host_log, "ci-host passed line")
    if _final_line(host_log, "ci-host") != log_match.group(0):
        raise AssertionError("ci-host passed line is not the final line")
    log_n = int(log_match.group(1))
    if page_n != log_n:
        raise AssertionError(f"host tests: page {page_n}, log {log_n}")


def check_ztest(page: str, ztest_log: str) -> None:
    cell = result_cell(step3(page), r"`ci\.sh fast`")
    page_match = one(
        re.compile(r"ztests (\d+) of (\d+) configurations, (\d+) of (\d+) cases"),
        cell,
        "ztests",
    )
    cfg = one(_CFG, ztest_log, "ztest configurations")
    cases = one(_CASES, ztest_log, "ztest cases")
    page_counts = tuple(int(page_match.group(i)) for i in range(1, 5))
    log_counts = (
        int(cfg.group(1)),
        int(cfg.group(2)),
        int(cases.group(1)),
        int(cases.group(2)),
    )
    if page_counts != log_counts:
        raise AssertionError(f"ztests: page {page_counts}, log {log_counts}")


def check_twister(page: str, twister_log: str) -> None:
    cell = result_cell(step3(page), r"`ci\.sh twister`")
    cfg_page = one(
        re.compile(r"(\d+) of (\d+) configurations passed and (\d+) built only"),
        cell,
        "twister configurations",
    )
    cases_page = one(re.compile(r"(\d+) of (\d+) cases"), cell, "twister cases")
    cfg = one(_CFG, twister_log, "twister configurations")
    cases = one(_CASES, twister_log, "twister cases")
    page_cfg = tuple(int(cfg_page.group(i)) for i in range(1, 4))
    log_cfg = (int(cfg.group(1)), int(cfg.group(2)), int(cfg.group(3)))
    page_cases = (int(cases_page.group(1)), int(cases_page.group(2)))
    log_cases = (int(cases.group(1)), int(cases.group(2)))
    if page_cfg != log_cfg or page_cases != log_cases:
        raise AssertionError(
            f"twister: page cfg {page_cfg} cases {page_cases}, log cfg {log_cfg} cases {log_cases}"
        )


def check_ml(page: str, ml_log: str) -> None:
    cell = result_cell(step3(page), r"`ci\.sh ml`")
    page_match = one(re.compile(r"(\d+) passed, (\d+) skipped\b"), cell, "ml counts")
    log_match = one(_PYTEST_SKIP, ml_log, "ci-ml pytest line")
    if _final_line(ml_log, "ci-ml") != log_match.group(0):
        raise AssertionError("ci-ml pytest line is not the final line")
    page_counts = (int(page_match.group(1)), int(page_match.group(2)))
    log_counts = (int(log_match.group(1)), int(log_match.group(2)))
    if page_counts != log_counts:
        raise AssertionError(f"ml counts: page {page_counts}, log {log_counts}")


def _board_counts(board_log: str) -> tuple[int, int, int, int]:
    summary = one(_PYTEST_SKIP, board_log, "board-selftest summary")
    if _final_line(board_log, "board-selftest") != summary.group(0):
        raise AssertionError("board-selftest summary is not the final line")
    real = re.findall(r"^SKIPPED \[1\].*needs the real board\b", board_log, re.M)
    slow = re.findall(r"^SKIPPED \[1\].*KWS_SELFTEST_SLOW=1", board_log, re.M)
    return int(summary.group(1)), int(summary.group(2)), len(real), len(slow)


def check_board(page: str, board_log: str) -> None:
    cell = result_cell(step3(page), r"`ci\.sh board-selftest` \(QEMU\)")
    page_match = one(
        re.compile(
            r"(\d+) passed, (\d+) skipped:\s+(\d+) need the real board, "
            r"(\d+) is the idle-wrap test that runs only with `KWS_SELFTEST_SLOW=1`"
        ),
        cell,
        "board-selftest",
    )
    page_counts = tuple(int(page_match.group(i)) for i in range(1, 5))
    log_counts = _board_counts(board_log)
    if page_counts != log_counts:
        raise AssertionError(f"board-selftest: page {page_counts}, log {log_counts}")


def _target_names(section: str) -> list[str]:
    found = re.findall(r"for\s+the eight targets \(([^)]*)\)", section)
    if len(found) != 1:
        raise AssertionError(f"eight-target sentence: {len(found)} matches, expected 1")
    return re.findall(r"`([^`]+)`", found[0])


def check_builds(page: str, regress: str) -> None:
    section = step3(page)
    row = re.findall(r"^\| `build\.sh`, (\d+) targets \| ([^|\n]+) \|[ \t]*$", section, re.M)
    if len(row) != 1:
        raise AssertionError(f"build.sh row: {len(row)} matches, expected 1")
    count = int(row[0][0])
    if row[0][1].strip() != "all built":
        raise AssertionError(f"builds: result cell {row[0][1]!r}")
    names = _target_names(section)
    built = re.findall(r"^build (\S+) OK$", regress, re.M)
    if len(names) != count or built != names:
        raise AssertionError(f"builds: row says {count}, targets {names}, build OK lines {built}")


def check_summary(regress: str, logs: dict[str, str]) -> None:
    fast = section_body(regress, "== ci.sh fast")
    _agree(_HOST, logs["host"], fast, "host passed line", final=True)
    _agree(_CFG, logs["ztest"], fast, "ztest configurations", final=False)
    _agree(_CASES, logs["ztest"], fast, "ztest cases", final=False)
    twister = section_body(regress, "== ci.sh twister")
    _agree(_CFG, logs["twister"], twister, "twister configurations", final=False)
    _agree(_CASES, logs["twister"], twister, "twister cases", final=False)
    ml = section_body(regress, "== ci.sh ml")
    _agree(_PYTEST_SKIP, logs["ml"], ml, "ci-ml pytest line", final=True)
    board = section_body(regress, "== ci.sh board-selftest")
    _agree(_PYTEST_SKIP, logs["board"], board, "board-selftest summary", final=True)


def check_head(regress: str, readme: str) -> None:
    first = regress.splitlines()[0] if regress else ""
    head = re.match(r"^# .*?\bhead=([0-9a-f]{40})\b", first)
    if not head:
        raise AssertionError(f"regress first line has no 40-hex head: {first!r}")
    commits = re.findall(r"commit `([0-9a-f]{7})`, `h2: refactor summary`", readme)
    if len(commits) != 1:
        raise AssertionError(f"refactor-summary commit in footprint README: {commits}")
    short = head.group(1)[:7]
    if short != commits[0]:
        raise AssertionError(f"head {short} != refactor-summary commit {commits[0]}")


def check_rc(regress: str) -> None:
    tail = regress.splitlines()[-4:]
    if "regress rc=0" not in tail:
        raise AssertionError(f"regress log does not end with regress rc=0: {tail!r}")
    lines = regress.splitlines()
    first = lines[0] if lines else ""
    if " dirty=0" not in first:
        raise AssertionError(f"regress first line does not contain dirty=0: {first!r}")
    ends = [line for line in lines if line.startswith("# end ")]
    if len(ends) != 1 or not ends[0].endswith(" dirty=0"):
        raise AssertionError(f"regress # end line must end with dirty=0: {ends!r}")
    found = step3(PAGE.read_text(encoding="utf-8")).count(_CLEAN_TREE)
    if found != 1:
        raise AssertionError(f"{_CLEAN_TREE!r} in Step 3: {found} matches, expected 1")


def check_named(page: str) -> None:
    names = named_logs(step3(page))
    disk = {path.name for path in LOG_DIR.iterdir()}
    if disk != names:
        raise AssertionError(f"refactor logs: named {sorted(names)}, directory {sorted(disk)}")


def check_no_home() -> None:
    files = sorted(path for path in LOG_DIR.iterdir() if path.is_file())
    if not files:
        raise AssertionError(f"{LOG_DIR.name} has no logs")
    for path in files:
        if b"/home/" in path.read_bytes():
            raise AssertionError(f"{path.name} contains /home/")


def test_ci_fast_host_passed_matches_log():
    page = PAGE.read_text(encoding="utf-8")
    check_host(page, load(page)["host"])


def test_ci_fast_ztest_matches_log():
    page = PAGE.read_text(encoding="utf-8")
    check_ztest(page, load(page)["ztest"])


def test_ci_twister_matches_log():
    page = PAGE.read_text(encoding="utf-8")
    check_twister(page, load(page)["twister"])


def test_ci_ml_matches_log():
    page = PAGE.read_text(encoding="utf-8")
    check_ml(page, load(page)["ml"])


def test_board_selftest_matches_log():
    page = PAGE.read_text(encoding="utf-8")
    check_board(page, load(page)["board"])


def test_eight_targets_all_built():
    page = PAGE.read_text(encoding="utf-8")
    check_builds(page, load(page)["regress"])


def test_regress_summary_matches_step_logs():
    page = PAGE.read_text(encoding="utf-8")
    logs = load(page)
    check_summary(logs["regress"], logs)


def test_regress_head_matches_footprint_readme():
    page = PAGE.read_text(encoding="utf-8")
    check_head(load(page)["regress"], README.read_text(encoding="utf-8"))


def test_regress_ends_with_rc_zero():
    page = PAGE.read_text(encoding="utf-8")
    check_rc(load(page)["regress"])


def test_named_refactor_logs_match_the_directory():
    check_named(PAGE.read_text(encoding="utf-8"))


def test_refactor_logs_do_not_contain_home():
    check_no_home()


def test_changed_host_passed_count_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    changed, n = re.subn(r"(host tests )305( passed)", r"\g<1>306\2", page, count=1)
    assert n == 1 and changed != page
    with pytest.raises(AssertionError, match="host tests"):
        check_host(changed, load(page)["host"])


def test_changed_ztest_case_count_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    changed, n = re.subn(r"74 of 74", "73 of 74", page, count=1)
    assert n == 1 and changed != page
    with pytest.raises(AssertionError, match="ztests"):
        check_ztest(changed, load(page)["ztest"])


def test_changed_built_only_count_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    changed, n = re.subn(r"4 built only", "3 built only", page, count=1)
    assert n == 1 and changed != page
    with pytest.raises(AssertionError, match="twister"):
        check_twister(changed, load(page)["twister"])


def test_changed_ml_passed_count_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    changed, n = re.subn(r"47 passed", "46 passed", page, count=1)
    assert n == 1 and changed != page
    with pytest.raises(AssertionError, match="ml counts"):
        check_ml(changed, load(page)["ml"])


def test_changed_board_skip_reason_count_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    changed, n = re.subn(r"5 need the real board", "4 need the real board", page, count=1)
    assert n == 1 and changed != page
    with pytest.raises(AssertionError, match="board-selftest"):
        check_board(changed, load(page)["board"])


def test_dropped_build_ok_line_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    regress = load(page)["regress"]
    changed, n = re.subn(r"(?m)^build \S+ OK\n", "", regress, count=1)
    assert n == 1 and changed != regress
    with pytest.raises(AssertionError, match="builds"):
        check_builds(page, changed)


def test_changed_target_name_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    changed = page.replace("`frdm-mcuboot-fault`", "`frdm-mcuboot-faulty`", 1)
    assert changed != page
    with pytest.raises(AssertionError, match="builds"):
        check_builds(changed, load(page)["regress"])


def test_changed_board_passed_line_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    board = load(page)["board"]
    assert board.count("16 passed, 6 skipped") == 1
    changed = board.replace("16 passed, 6 skipped", "15 passed, 7 skipped", 1)
    with pytest.raises(AssertionError, match="board-selftest"):
        check_board(page, changed)


def test_changed_regress_first_dirty_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    regress = load(page)["regress"]
    lines = regress.splitlines()
    assert lines[0].count(" dirty=0") == 1
    lines[0] = lines[0].replace(" dirty=0", " dirty=1", 1)
    changed = "\n".join(lines) + ("\n" if regress.endswith("\n") else "")
    assert changed.splitlines()[0] != regress.splitlines()[0]
    assert [line for line in changed.splitlines() if line.startswith("# end ")] == [
        line for line in regress.splitlines() if line.startswith("# end ")
    ]
    with pytest.raises(AssertionError, match="dirty=0"):
        check_rc(changed)


def test_changed_regress_end_dirty_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    regress = load(page)["regress"]
    lines = regress.splitlines()
    ends = [i for i, line in enumerate(lines) if line.startswith("# end ")]
    assert len(ends) == 1 and lines[ends[0]].endswith(" dirty=0")
    lines[ends[0]] = lines[ends[0]][: -len(" dirty=0")] + " dirty=1"
    changed = "\n".join(lines) + ("\n" if regress.endswith("\n") else "")
    assert changed.splitlines()[0] == regress.splitlines()[0]
    with pytest.raises(AssertionError, match="dirty=0"):
        check_rc(changed)


def test_changed_results_link_is_caught():
    page = PAGE.read_text(encoding="utf-8")
    new = "[`docs/results/refactor/`](../results/m2/)"
    assert page.count(_RESULTS_LINK) == 1
    changed = page.replace(_RESULTS_LINK, new, 1)
    assert changed != page
    with pytest.raises(AssertionError, match="results directory link"):
        results_paragraph(step3(changed))
