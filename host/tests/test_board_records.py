"""The board harness reads device records through kwshost.results.parse_line.

kwsboard.record() returns a record of the awaited type or None. A malformed line of that type (a line cut by a
reset, say) is not accepted half-parsed: it is written to the console log as a note, and a Console waiting for that
type keeps reading until a valid record arrives.
"""

import queue
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402

V = "KWS V fw=0.1.0 git=123456789012 slot=0 img=confirmed clk=150000000 model=6d36665f clip=9f9772db slots=32"
S = "KWS S rx=10 proc=10 drop=0 lvl=0 lost=0 hwm=1 run=1 skip=0 miss=0"


def test_record_returns_only_valid_records_of_the_awaited_type():
    notes: list[str] = []
    v = kwsboard.record(V, "V", notes.append)
    assert v["git"] == "123456789012" and v["clip"] == "9f9772db" and v["slots"] == 32
    assert kwsboard.record(V, "S", notes.append) is None
    assert kwsboard.record(f"# 12:00:00 during flash: {V}", "V", notes.append) is None
    assert kwsboard.record("KWS I stream=ready", "V", notes.append) is None
    assert kwsboard.record("*** Booting Zephyr OS build 41d10b597304 ***", "V", notes.append) is None
    assert kwsboard.record("kws: next window's INT8 features follow as a KWS F line", "F", notes.append) is None
    assert notes == []

    cut = "KWS S rx=10 proc=10 drop=0 lvl"
    assert kwsboard.record(cut, "S", notes.append) is None
    assert notes == [f"malformed KWS S: {cut}"]
    assert kwsboard.record(cut, "V", notes.append) is None  # not the awaited type: not noted
    assert kwsboard.record(cut, "S") is None  # no note callback: skipped quietly
    assert len(notes) == 1


def _console(tmp_path, lines):
    q: "queue.Queue[str]" = queue.Queue()
    for line in lines:
        q.put(line)
    return kwsboard.Console(q, lambda _data: None, tmp_path / "console.log")


def test_console_skips_malformed_awaited_lines(tmp_path):
    cut_v = "KWS V fw=0.1.0 git=be2cb6732e04 slot=0 img=conf*** Booting Zephyr OS build 41d10b597304 ***"
    cut_s = "KWS S rx=10 proc=10 drop=0 lvl=0 lo"
    con = _console(tmp_path, [cut_v, V, cut_s, S])
    v = con.banner(timeout=1)
    s = con.stats(timeout=1)
    con.close()
    assert v["git"] == "123456789012" and v["slots"] == 32
    assert s == {"rx": 10, "proc": 10, "drop": 0, "lvl": 0, "lost": 0, "hwm": 1, "run": 1, "skip": 0, "miss": 0}
    assert con.lines == [cut_v, V, cut_s, S]
    log = (tmp_path / "console.log").read_text().splitlines()
    notes = [line for line in log if line.startswith("# ")]
    assert any(line.endswith(f"malformed KWS V: {cut_v}") for line in notes), notes
    assert any(line.endswith(f"malformed KWS S: {cut_s}") for line in notes), notes
