"""scripts/invoke_cycles.py, the parts that need no probe: symbol lookup, counter wrap, summary, missing build."""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("invoke_cycles", ROOT / "scripts" / "invoke_cycles.py")
ic = importlib.util.module_from_spec(_spec)
sys.modules["invoke_cycles"] = ic
_spec.loader.exec_module(ic)

NM = """\
10004cb4 T _ZN6tflite16MicroInterpreter6InvokeEv
10004d00 t _ZN6tflite16MicroInterpreter6InvokeEv.part.0
300176a4 D SystemCoreClock
         U memcpy
10000400 T main
"""


def test_symbols_finds_exact_names_only():
    got = ic.symbols(NM, [ic.INVOKE, "SystemCoreClock", "absent"])
    assert got == {ic.INVOKE: 0x10004CB4, "SystemCoreClock": 0x300176A4}


def test_cycles_wraps_at_32_bits():
    assert ic.cycles(100, 843_643) == 843_543
    assert ic.cycles(0xFFFF_FFF0, 0x10) == 0x20


def test_summary_min_median_max():
    assert ic.summary([843_545, 843_543, 843_543]) == (843_543, 843_543, 843_545)
    assert ic.summary([1, 2, 3, 4]) == (1, 2.5, 4)


def test_unbuilt_dir_exits_2_without_a_probe(tmp_path, capsys):
    assert ic.main([str(tmp_path)]) == 2
    assert "not built" in capsys.readouterr().out
