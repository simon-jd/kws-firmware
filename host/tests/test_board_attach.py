"""The power-cycle check (`--attach`): it runs alone, on the image already running, and never with a reset.

After the board was unplugged and plugged back in by hand, `board-test.sh ... --attach` must not flash or reset the
board before the check reads it, so every other test skips. Without --attach the check skips (it needs the hand-made
power cycle). The running time comes from the newest frame number of the timer path.
"""

import ast
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

import kwsboard  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from test_board_flash import _options  # noqa: E402

_spec = importlib.util.spec_from_file_location("kws_board_conftest_attach", ROOT / "tests" / "board" / "conftest.py")
conftest = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(conftest)


def test_attach_option_defaults_off():
    assert _options().parse_args([]).attach is False
    assert _options().parse_args(["--attach"]).attach is True


@pytest.mark.parametrize("attach_only,attach_test,skips", [
    (False, False, False),  # a normal session runs the normal tests
    (False, True, True),    # the power-cycle check needs --attach
    (True, False, True),    # --attach: nothing else may flash or reset first
    (True, True, False),
])
def test_attach_runs_the_power_cycle_check_alone(attach_only, attach_test, skips):
    assert (conftest.attach_skip_reason(attach_only, attach_test) is not None) is skips


def _marks() -> dict[str, set[str]]:
    """pytest.mark names on each test function of tests/board/test_m0_boot.py (read, not imported)."""
    tree = ast.parse((ROOT / "tests" / "board" / "test_m0_boot.py").read_text())
    out = {}
    for f in tree.body:
        if isinstance(f, ast.FunctionDef) and f.name.startswith("test_"):
            out[f.name] = {d.attr for d in f.decorator_list
                           if isinstance(d, ast.Attribute) and isinstance(d.value, ast.Attribute)
                           and d.value.attr == "mark"}
    return out


def test_power_cycle_check_is_the_only_attach_test_and_board_only():
    marks = _marks()
    assert {"attach", "board_only"} <= marks["test_running_image_after_power_cycle"]
    assert [n for n, m in marks.items() if "attach" in m] == ["test_running_image_after_power_cycle"], marks


def test_timer_uptime_from_frame_number():
    assert kwsboard.timer_uptime_s(99) == pytest.approx(1.0)  # window 0 ends at frame 99, 1 s in
    assert kwsboard.timer_uptime_s(93109) == pytest.approx(931.1)
