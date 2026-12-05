"""Task 13. Compare the signed CPU and Neutron images on exactly the same timer windows."""
from __future__ import annotations

import hashlib
import re
import zlib

import pytest
from checks import labels, timing
from kwsboard import ROOT
from kwshost.constants import CLIP_WINDOWS, FE_COEFFS, FE_COLUMNS
from kwshost.results import parse_lines
from stagecapture import WARMUP_R, capture

pytestmark = [pytest.mark.m4, pytest.mark.board_only]
N = 200


def _run(boot, build_dir, expected, model_id, clip_id, baud):
    con = boot(build_dir)
    banner = con.banner()
    assert banner["model"] == model_id and banner["clip"] == clip_id, banner
    assert re.fullmatch(r"[0-9a-f]{12,40}", banner["git"]), f"expected clean firmware revision: {banner}"
    after_banner = len(con.lines)
    lines, breakdown = capture(con, N, baud)
    verdicts = parse_lines(con.lines[after_banner:]).u
    assert len(verdicts) == 1 and (verdicts[0]["st"], verdicts[0].get("err")) == ("pass", 0), (
        f"expected one passing self-test verdict from {banner}: {verdicts}"
    )
    records = parse_lines(lines).r
    assert [r["w"] for r in records] == list(range(WARMUP_R, WARMUP_R + N))
    comparison, errors = labels(lines, expected)
    assert comparison.windows == N and comparison.seq_errors == 0, comparison
    assert breakdown["windows"] == N and breakdown["rep_lost"] == 0, breakdown
    con.note(f"model={model_id} labels={comparison.matches}/{N} max_score_diff={comparison.max_score_diff} "
             f"timing={timing(lines)}")
    return con, banner, records, errors


def _diagnostic_features(con):
    # Replay the four clip positions with top-1 differences in the first run.
    # "features" prints the next input tensor. Keep UART requests outside the timed interval.
    samples = {}
    # Printing 490 values can delay the queued R lines by several strides.
    # Take position 13 on the next lap so no two requests are closer than 1.5 s.
    for w in (256, 315, 358, 373):
        phase = w % CLIP_WINDOWS
        con.read_until(lambda line: f"KWS R w={w - 1} " in line, timeout=20)
        got, values = con.features()
        assert got == w and len(values) == FE_COEFFS * FE_COLUMNS, (got, w, len(values))
        samples[phase] = values
    return samples


def test_cpu_vs_npu(ctx, boot, expected):
    if ctx.npu_build_dir is None:
        pytest.skip("pass --npu-build-dir to compare the two images")
    model_dir = ctx.npu_build_dir / "app/neutron_model"
    original = (ROOT / "app/model/model.sha256").read_text().split()[0]
    assert hashlib.sha256((model_dir / "dscnn_int8.tflite").read_bytes()).hexdigest() == original
    compiled = hashlib.sha256((model_dir / "dscnn_mcxn94x.tflite").read_bytes()).hexdigest()
    assert compiled[:8] != original[:8]
    clip_id = f"{zlib.crc32((ROOT / 'app/audio/clip.bin').read_bytes()):08x}"
    cpu_con, cpu, cpu_results, errors = _run(boot, ctx.build_dir, expected, original[:8], clip_id, ctx.target.baud)
    assert not errors, errors
    cpu_features = _diagnostic_features(cpu_con)
    con, npu, npu_results, _ = _run(boot, ctx.npu_build_dir, expected, compiled[:8], clip_id, ctx.target.baud)
    for field in ("git", "clk", "slots", "slot", "img", "fw"):
        assert cpu[field] == npu[field], (cpu, npu)
    assert _diagnostic_features(con) == cpu_features
    con.note("identical CPU/NPU input tensors at clip positions 13, 16, 75, 118")
    agree = sum(a["top"] == b["top"] for a, b in zip(cpu_results, npu_results, strict=True))
    con.note(f"top-1 agreement {agree}/{N}")
    assert agree >= 0.95 * N
