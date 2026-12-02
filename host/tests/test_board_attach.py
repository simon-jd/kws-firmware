"""The power-cycle check (`--attach`): it runs alone, on the image already running, and never with a reset.

After the board was unplugged and plugged back in by hand, `board-test.sh ... --attach` must not flash or reset the
board before the check reads it, so every other test skips. Without --attach the check skips (it needs the hand-made
power cycle). The running time comes from the newest frame number of the timer path; the start it gives must match
when udev saw the probe's VCOM appear, which a reset does not change.
"""

import ast
import importlib.util
import sys
import time
from datetime import datetime, timedelta, timezone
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


T0 = datetime(2026, 12, 2, 9, 0, 0, tzinfo=timezone.utc)
PROPS = """DEVPATH=/devices/pci0000:00/0000:00:14.0/usb1/1-3/1-3:1.2/tty/ttyACM0
DEVNAME=/dev/ttyACM0
ID_SERIAL_SHORT=K2PZMCWNYNPM2
USEC_INITIALIZED=2071339623372
"""


def test_udev_time_is_converted_from_the_monotonic_clock():
    # initialized 1000 s (monotonic) before now
    got = kwsboard.udev_initialized(PROPS, 2071339.623372 + 1000.0, T0)
    assert got == T0 - timedelta(seconds=1000)
    assert kwsboard.udev_initialized("DEVNAME=/dev/ttyACM0\n", 5.0, T0) is None
    assert kwsboard.udev_initialized("USEC_INITIALIZED=0\n", 5.0, T0) is None


def test_enumerated_at_reads_udevadm(tmp_path):
    # USEC_INITIALIZED counts CLOCK_MONOTONIC, which is time.monotonic() on Linux: a device udev set up 10 s ago
    usec = int((time.monotonic() - 10.0) * 1e6)
    fake = tmp_path / "udevadm"
    fake.write_text("#!/bin/sh\n[ \"$3\" = --name=/dev/ttyACM0 ] || exit 1\n"
                    f"printf 'ID_SERIAL_SHORT=K2PZ\\nUSEC_INITIALIZED={usec}\\n'\n")
    fake.chmod(0o755)
    when, probe = kwsboard.enumerated_at("/dev/ttyACM0", udevadm=str(fake))
    assert probe == "K2PZ"
    ago = (datetime.now(timezone.utc) - when).total_seconds()
    assert 9.9 < ago < 11.0, when
    assert kwsboard.enumerated_at("/dev/ttyACM0", udevadm=str(tmp_path / "absent")) == (None, "")


@pytest.mark.parametrize("gap_s,uptime_s,ok", [
    (-2.0, 60.0, True),       # probe enumerates a little after the image starts: a power cycle
    (3.0, 60.0, True),
    (-6.0, 60.0, False),
    (6.0, 60.0, False),
    (6000.0, 2000.0, False),  # reset long after the probe enumerated
    (-7000.0, 9000.0, False),  # the image ran on through a USB re-enumeration
    (40.0, 86400.0, True),    # a day later: 5 s + 1000 ppm of the uptime
    (95.0, 86400.0, False),
])
def test_cold_start_needs_the_image_to_start_with_the_probe(gap_s, uptime_s, ok):
    err = kwsboard.cold_start_error(T0 + timedelta(seconds=gap_s), T0, uptime_s)
    assert (err is None) is ok, err
    if gap_s > 0 and not ok:
        assert "reset, not power-cycled" in err
    if gap_s < 0 and not ok:
        assert "kept power" in err


def test_cold_start_without_a_udev_time_fails():
    assert "cannot tell" in kwsboard.cold_start_error(T0, None, 10.0)


def _power_cycle_test() -> ast.FunctionDef:
    tree = ast.parse((ROOT / "tests" / "board" / "test_m0_boot.py").read_text())
    return next(f for f in tree.body
                if isinstance(f, ast.FunctionDef) and f.name == "test_running_image_after_power_cycle")


def test_power_cycle_check_asserts_the_cold_start():
    """The check is board-only, so on the host its body is read, not run: from the frame number to the assert, each
    value is computed once, from the right inputs, and the cold-start verdict is asserted right after it."""
    f = _power_cycle_test()
    stores = {}
    for node in ast.walk(f):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                stores.setdefault(ast.unparse(target), []).append(ast.unparse(node.value))
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign, ast.NamedExpr)):
            stores.setdefault(ast.unparse(node.target), []).append(ast.unparse(node))
    assert stores["seq"] == ["int(R_SEQ.search(line).group(1))"]
    assert stores["up"] == ["timer_uptime_s(seq)"]
    assert stores["started"] == ["datetime.now(timezone.utc) - timedelta(seconds=up)"]
    assert stores["(enumerated, probe)"] == ["enumerated_at(ctx.target.port)"]
    assert stores["err"] == ["cold_start_error(started, enumerated, up)"]
    names = [n.id for n in ast.walk(f) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]
    for name in ("seq", "up", "started", "enumerated", "probe", "err"):
        assert names.count(name) == 1, (name, names)
    blocks = [b for node in ast.walk(f) for b in (getattr(node, "body", None),) if isinstance(b, list)]
    block = next(b for b in blocks if any(isinstance(s, ast.Assign) and ast.unparse(s.targets[0]) == "err" for s in b))
    i = next(i for i, s in enumerate(block) if isinstance(s, ast.Assign) and ast.unparse(s.targets[0]) == "err")
    assert ast.unparse(block[i + 1]) == "assert err is None, err"
