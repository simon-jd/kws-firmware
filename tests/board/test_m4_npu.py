"""M4: the same clip on the CPU (CMSIS-NN) and on the Neutron NPU (Task 13). Needs --npu-build-dir.

There is no NPU build of the app yet: it needs the model converted with neutron-converter (Task 13), and
scripts/build.sh has no NPU target. Until then this test skips and M4 is the CPU side only.
"""
from __future__ import annotations

import pytest
from checks import labels, timing
from kwshost.results import parse_lines

pytestmark = [pytest.mark.m4, pytest.mark.board_only]

N = 200


def _run(boot, build_dir, expected):
    con = boot(build_dir)
    v = con.banner()
    lines = con.read_until(lambda l: f"KWS R w={N - 1} " in l, timeout=60 + N * 0.2)
    s = con.stats()
    c, err = labels(lines, expected)
    return con, v, {r["w"]: r for r in parse_lines(lines).r}, timing(lines), s, c, err


def test_cpu_vs_npu(ctx, boot, expected):
    if ctx.npu_build_dir is None or not (ctx.npu_build_dir / "zephyr/zephyr.elf").exists():
        pytest.skip("no NPU build (--npu-build-dir): none until the model is converted with neutron-converter (Task 13)")
    _, v_cpu, r_cpu, t_cpu, s_cpu, c_cpu, e_cpu = _run(boot, ctx.build_dir, expected)
    con, v_npu, r_npu, t_npu, s_npu, c_npu, e_npu = _run(boot, ctx.npu_build_dir, expected)
    common = sorted(set(r_cpu) & set(r_npu))
    agree = sum(r_cpu[w]["top"] == r_npu[w]["top"] for w in common)
    con.note(f"CPU model {v_cpu['model']} timing {t_cpu} S {s_cpu} labels {c_cpu.matches}/{c_cpu.windows}")
    con.note(f"NPU model {v_npu['model']} timing {t_npu} S {s_npu} labels {c_npu.matches}/{c_npu.windows}")
    con.note(f"top-1 agreement {agree}/{len(common)}")
    assert not e_cpu, e_cpu
    assert len(common) >= N // 2
    # The NPU model is a different conversion: report agreement, require it to be high, not identical.
    assert agree >= 0.95 * len(common), f"CPU/NPU top-1 agreement {agree}/{len(common)}"
