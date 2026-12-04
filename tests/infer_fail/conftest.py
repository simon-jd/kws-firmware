"""Console fixture for kws.app.infer_fail. Same reader as tests/app, own directory so the
pipeline scenario (pytest_root tests/app) does not collect this test on an image whose
inference never fails.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "host"))

_spec = importlib.util.spec_from_file_location("kws_app_harness", ROOT / "tests" / "app" / "conftest.py")
_app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_app)

Console = _app.Console
EXPECTED = _app.EXPECTED


@pytest.fixture
def console(dut) -> Console:
    c = Console(dut)
    line = c.read_until(lambda l: c._take(l, "V") is not None, timeout=60)[-1]
    banner = c._take(line, "V")
    assert banner is not None
    c.banner = banner
    return c


@pytest.fixture(scope="session")
def expected():
    from kwshost.compare import load_expected

    return load_expected(EXPECTED)
