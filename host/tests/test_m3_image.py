"""A missing upgrade image fails the board run and still skips under --qemu."""
from __future__ import annotations

import sys
import warnings
from pathlib import Path

import pytest

# Imported for _image(), outside the board suite that registers these marks.
warnings.filterwarnings(
    "ignore",
    message=r"Unknown pytest\.mark\.(m3|board_only)\b",
    category=pytest.PytestUnknownMarkWarning,
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "board"))

from test_m3_upgrade import _image  # noqa: E402


class _Ctx:
    def __init__(self, qemu: bool, build_dir: Path):
        self.qemu = qemu
        self.build_dir = build_dir


def _missing(tmp_path: Path, qemu: bool) -> _Ctx:
    # Sibling of --build-dir, the path _image() checks: build/app-<name>/app/zephyr/zephyr.signed.bin.
    return _Ctx(qemu, tmp_path / "build" / "app-qemu-m33")


def test_missing_upgrade_image_skips_on_qemu(tmp_path):
    with pytest.raises(pytest.skip.Exception, match="not built") as exc:
        _image(_missing(tmp_path, True), "frdm-mcuboot-next")
    assert "bash scripts/build.sh frdm-mcuboot-next" in str(exc.value)


def test_missing_upgrade_image_fails_on_the_board(tmp_path):
    # Catch the skip here. Left to propagate, pytest would mark this test skipped
    # instead of failed, and a missing image on the board would still look green.
    try:
        _image(_missing(tmp_path, False), "frdm-mcuboot-fault")
    except pytest.skip.Exception as exc:
        raise AssertionError(f"skipped instead of failed: {exc}") from None
    except pytest.fail.Exception as exc:
        assert "not built" in str(exc)
        assert "bash scripts/build.sh frdm-mcuboot-fault" in str(exc)
        return
    raise AssertionError("missing image neither failed nor skipped")
