"""Host constants stay equal to the C defines they mirror, and to the ML copies.

ml/kws does not import kwshost, so clip.py and features.py keep their own names.
This test is what fails if one side is edited without the other.
"""

from __future__ import annotations

import ast
import csv
import re
from pathlib import Path

from kwshost import constants

ROOT = Path(__file__).resolve().parents[2]

# #define NAME <integer>, optional U suffix, the form used in the three headers.
_DEFINE = re.compile(
    r"^[ \t]*#define[ \t]+([A-Za-z_][A-Za-z0-9_]*)[ \t]+(\d+)U?\b",
    re.MULTILINE,
)

# (header, C define, kwshost.constants attribute)
_C_MIRRORS = (
    ("app/src/kws_app.h", "KWS_STRIDE_FRAMES", "STRIDE_FRAMES"),
    ("app/src/kws_app.h", "KWS_WINDOW_FRAMES", "WINDOW_FRAMES"),
    ("app/src/kws_app.h", "KWS_DEADLINE_US", "DEADLINE_US"),
    ("lib/kwscore/include/kws/ring.h", "KWS_FRAME_SAMPLES", "FRAME_SAMPLES"),
    ("lib/kwscore/include/kws/features.h", "KWS_FE_COLUMNS", "FE_COLUMNS"),
    ("lib/kwscore/include/kws/features.h", "KWS_FE_COEFFS", "FE_COEFFS"),
)


def _c_defines(path: Path) -> dict[str, int]:
    return {name: int(value) for name, value in _DEFINE.findall(path.read_text())}


def _module_ints(path: Path) -> dict[str, int]:
    """Module-level `NAME = <int>` assignments, read with ast so the ML tree is not imported."""
    tree = ast.parse(path.read_text(), filename=str(path))
    found: dict[str, int] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name):
            continue
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, SyntaxError):
            continue
        if type(value) is int:
            found[target.id] = value
    return found


def test_constants_match_c_defines():
    for rel, c_name, py_name in _C_MIRRORS:
        defines = _c_defines(ROOT / rel)
        assert c_name in defines, f"{rel} has no integer #define {c_name}"
        got = getattr(constants, py_name)
        assert got == defines[c_name], f"{py_name}={got} but {rel} {c_name}={defines[c_name]}"


def test_ml_copies_match_constants():
    clip = _module_ints(ROOT / "ml/kws/clip.py")
    features = _module_ints(ROOT / "ml/kws/features.py")
    assert clip["FRAME"] == constants.FRAME_SAMPLES
    assert clip["STRIDE_SAMPLES"] == constants.STRIDE_FRAMES * constants.FRAME_SAMPLES
    assert features["SR"] == constants.SAMPLE_RATE
    assert features["NCOL"] == constants.FE_COLUMNS
    assert features["NMFCC"] == constants.FE_COEFFS
    assert features["CLIP"] == constants.WINDOW_FRAMES * constants.FRAME_SAMPLES


def test_clip_windows_match_expected_csvs():
    """One row per window of the looped clip; window w ends at frame STRIDE * w + WINDOW - 1."""
    with open(ROOT / "app/audio/expected_results.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == constants.CLIP_WINDOWS
    stride_samples = constants.STRIDE_FRAMES * constants.FRAME_SAMPLES
    window_samples = constants.WINDOW_FRAMES * constants.FRAME_SAMPLES
    for w, row in enumerate(rows):
        assert int(row["w"]) == w
        assert int(row["end_seq"]) == constants.STRIDE_FRAMES * w + constants.WINDOW_FRAMES - 1, row
        assert int(row["end_sample"]) == window_samples + stride_samples * w, row
    with open(ROOT / "app/audio/expected_features.csv", newline="") as f:
        feats = list(csv.reader(f))
    assert len(feats) == constants.CLIP_WINDOWS
    assert {len(r) for r in feats} == {1 + constants.FE_COLUMNS * constants.FE_COEFFS}
