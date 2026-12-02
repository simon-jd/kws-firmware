"""Board console logs are one file per pytest session, not one file per calendar day.

A same-day rerun used to append a second boot to `<date>-<test>.log`. `kwshost check` then
saw backward seq steps, and `kwshost report` pooled latency across runs. The name is
`<stamp>-<test>.log`: the session start in UTC, `YYYY-MM-DDTHHMMSSZ`, with `-2`, `-3`, ...
when that file already exists. One test still has one path, so every Console it opens appends.
"""

import importlib.util
import queue
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402

_BOARD = None


def _board_conftest():
    global _BOARD
    if _BOARD is None:
        path = ROOT / "tests" / "board" / "conftest.py"
        spec = importlib.util.spec_from_file_location("kws_board_conftest", path)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        _BOARD = mod
    return _BOARD


class _Module:
    def __init__(self, name: str):
        self.__name__ = name


class _Node:
    def __init__(self, module_name: str, name: str):
        self.module = _Module(module_name)
        self.name = name


class _Request:
    def __init__(self, module_name: str, name: str):
        self.node = _Node(module_name, name)


class _Ctx:
    def __init__(self, results, stamp: str):
        self.results = results
        self.stamp = stamp


def _log_path(results, module_name: str, test_name: str, now: datetime) -> Path:
    """The session's log path: one stamp, then the `log_path` fixture's naming."""
    ctx = _Ctx(results, kwsboard.session_stamp(now))
    return _board_conftest().log_path.__wrapped__(_Request(module_name, test_name), ctx)


def _write_console(path: Path, lines: list[str]) -> None:
    """One Console, as attach/boot opens it: read `lines` so they are appended to `path`."""
    q: queue.Queue[str] = queue.Queue()
    for line in lines:
        q.put(line)
    con = kwsboard.Console(q, lambda data: None, path)
    try:
        for line in lines:
            assert con.readline(1.0) == line
    finally:
        con.close()


def test_same_day_sessions_get_different_log_files(tmp_path):
    """12:00:05 and 12:00:41 UTC are the same minute, and must not share a file."""
    name = "test_inference_and_latency"
    early = datetime(2026, 12, 2, 12, 0, 5, tzinfo=timezone.utc)
    later = datetime(2026, 12, 2, 12, 0, 41, tzinfo=timezone.utc)
    first = _log_path(tmp_path, "test_m2_realtime", name, early)
    second = _log_path(tmp_path, "test_m2_realtime", name, later)
    assert first != second, f"same-day sessions share {first.name}"
    assert first.name == "2026-12-02T120005Z-test_inference_and_latency.log"
    assert second.name == "2026-12-02T120041Z-test_inference_and_latency.log"


def test_same_second_session_does_not_append_to_the_existing_file(tmp_path):
    """A second session in the same UTC second takes `-2`, then `-3`, and leaves the first file."""
    now = datetime(2026, 12, 2, 12, 0, 5, tzinfo=timezone.utc)
    stamp = kwsboard.session_stamp(now)
    name = "test_inference_and_latency"
    original = "KWS V fw=0.1.0\nKWS S seq=1\n"
    first = _log_path(tmp_path, "test_m2_realtime", name, now)
    first.parent.mkdir(parents=True)
    first.write_text(original)

    second = _log_path(tmp_path, "test_m2_realtime", name, now)
    assert second != first, f"same-second sessions share {first.name}"
    assert second.name == f"{stamp}-test_inference_and_latency-2.log"
    assert not second.exists()
    assert first.read_text() == original

    second.write_text("second run\n")
    third = _log_path(tmp_path, "test_m2_realtime", name, now)
    assert third.name == f"{stamp}-test_inference_and_latency-3.log"
    assert not third.exists()
    assert first.read_text() == original
    assert second.read_text() == "second run\n"


def test_one_session_appends_every_console_to_one_file(tmp_path):
    """M3 opens several Consoles on the one path of the test. Both boots stay in that file, in order."""
    now = datetime(2026, 12, 2, 1, 2, 3, tzinfo=timezone.utc)
    path = _log_path(tmp_path, "test_m3_upgrade", "test_upgrade_and_revert", now)
    first = ["KWS V fw=0.1.0 slot=0", "KWS U st=pass"]
    second = ["KWS V fw=0.1.1 slot=1", "KWS U st=pass act=confirmed"]
    _write_console(path, first)
    _write_console(path, second)
    # Each device line is stored bare in Console.lines and written with a UTC arrival prefix.
    body = []
    for line in path.read_text().splitlines():
        m = re.match(r"^(\d{2}:\d{2}:\d{2}\.\d{3}) (.*)$", line)
        assert m, line
        body.append(m.group(2))
    assert body == first + second
    stamped = kwsboard.session_stamp(now)
    assert not (path.parent / f"{stamped}-test_upgrade_and_revert-2.log").exists()


def test_stamp_is_utc_to_the_second():
    """`YYYY-MM-DDTHHMMSSZ`, and an aware clock in another zone is converted to UTC."""
    naive = datetime(2026, 12, 2, 1, 2, 3)
    utc = datetime(2026, 12, 2, 1, 2, 3, tzinfo=timezone.utc)
    plus8 = datetime(2026, 12, 2, 9, 2, 3, tzinfo=timezone(timedelta(hours=8)))
    minus5 = datetime(2026, 12, 1, 20, 2, 3, tzinfo=timezone(timedelta(hours=-5)))
    assert kwsboard.session_stamp(naive) == "2026-12-02T010203Z"
    assert kwsboard.session_stamp(utc) == "2026-12-02T010203Z"
    assert kwsboard.session_stamp(plus8) == "2026-12-02T010203Z"
    assert kwsboard.session_stamp(minus5) == "2026-12-02T010203Z"


def test_log_path_uses_the_stamp_taken_for_the_session(tmp_path):
    """The fixture names the file from `ctx.stamp`; it does not read the clock again."""
    ctx = _Ctx(tmp_path, "2026-12-02T120005Z")
    path = _board_conftest().log_path.__wrapped__(
        _Request("test_m2_realtime", "test_inference_and_latency"), ctx)
    assert path == tmp_path / "m2" / "2026-12-02T120005Z-test_inference_and_latency.log"
    bracketed = _board_conftest().log_path.__wrapped__(
        _Request("test_m2_realtime", "test_slow_consumer[250]"), ctx)
    assert bracketed.name == "2026-12-02T120005Z-test_slow_consumer-250.log"


def test_qemu_and_board_result_roots_are_unchanged():
    assert kwsboard.default_results_dir(False) == "docs/results"
    assert kwsboard.default_results_dir(True) == "build/board-selftest"


def test_milestone_directory_is_unchanged(tmp_path):
    now = datetime(2026, 12, 2, 1, 2, 3, tzinfo=timezone.utc)
    modules = {
        "test_m0_boot": "m0",
        "test_m1_input": "m1",
        "test_m2_realtime": "m2",
        "test_m3_upgrade": "m3",
        "test_m4_npu": "m4",
        "tests.board.test_m2_realtime": "m2",
        "test_notes": "misc",
    }
    for module, milestone in modules.items():
        path = _log_path(tmp_path, module, "test_banner", now)
        assert path.parent == tmp_path / milestone
        rooted = kwsboard.log_file(kwsboard.default_results_dir(False), milestone, "test_banner", "STAMP")
        assert rooted.as_posix() == f"docs/results/{milestone}/STAMP-test_banner.log"
        qemu = kwsboard.log_file(kwsboard.default_results_dir(True), milestone, "test_banner", "STAMP")
        assert qemu.as_posix() == f"build/board-selftest/{milestone}/STAMP-test_banner.log"
