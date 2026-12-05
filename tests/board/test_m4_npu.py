"""Task 13. Compare the signed CPU and Neutron images on exactly the same timer windows."""
from __future__ import annotations

import hashlib
import zlib

import pytest
from checks import labels, timing
from kwsboard import ROOT
from kwshost.results import parse_lines
from stagecapture import WARMUP_R, capture

pytestmark = [pytest.mark.m4, pytest.mark.board_only]
N = 200


def _run(boot, build_dir, expected, model_id, clip_id, baud):
    con = boot(build_dir)
    banner = con.banner()
    assert banner["model"] == model_id and banner["clip"] == clip_id, banner
    lines, breakdown = capture(con, N, baud)
    records = parse_lines(lines).r
    assert [r["w"] for r in records] == list(range(WARMUP_R, WARMUP_R + N))
    comparison, errors = labels(lines, expected)
    assert comparison.windows == N and comparison.seq_errors == 0, comparison
    assert breakdown["windows"] == N and breakdown["rep_lost"] == 0, breakdown
    con.note(f"model={model_id} labels={comparison.matches}/{N} max_score_diff={comparison.max_score_diff} "
             f"timing={timing(lines)}")
    return con, banner, records, errors


def test_cpu_vs_npu(ctx, boot, expected):
    if ctx.npu_build_dir is None:
        pytest.skip("pass --npu-build-dir to compare the two images")
    model_dir = ctx.npu_build_dir / "app/neutron_model"
    original = (ROOT / "app/model/model.sha256").read_text().split()[0]
    assert hashlib.sha256((model_dir / "dscnn_int8.tflite").read_bytes()).hexdigest() == original
    compiled = hashlib.sha256((model_dir / "dscnn_mcxn94x.tflite").read_bytes()).hexdigest()
    assert compiled[:8] != original[:8]
    clip_id = f"{zlib.crc32((ROOT / 'app/audio/clip.bin').read_bytes()):08x}"
    _, cpu, cpu_results, errors = _run(boot, ctx.build_dir, expected, original[:8], clip_id, ctx.target.baud)
    assert not errors, errors
    con, npu, npu_results, _ = _run(boot, ctx.npu_build_dir, expected, compiled[:8], clip_id, ctx.target.baud)
    for field in ("git", "clk", "slots", "slot", "img", "fw"):
        assert cpu[field] == npu[field], (cpu, npu)
    agree = sum(a["top"] == b["top"] for a, b in zip(cpu_results, npu_results, strict=True))
    con.note(f"top-1 agreement {agree}/{N}")
    assert agree >= 0.95 * N
