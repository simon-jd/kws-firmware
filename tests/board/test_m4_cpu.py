"""M4: CPU busy time and per-stage timing on one image (Task 13)."""

from __future__ import annotations

import pytest
from stagecapture import WARMUP_R, capture

pytestmark = pytest.mark.m4


def test_cpu_stage_timing(ctx, boot):
    """N windows on the default image: busy time and the feature, invoke and report stages.

    N is 50 under QEMU and 200 on the board (the same count as test_cpu_vs_npu).

    The shell and printk share one UART. printk writes a report line byte by byte
    and the shell transmits from an interrupt, so the echo of a command typed
    while results are printing can land inside a line and make it unreadable.
    The capture sends nothing until both periodic S lines have been read.
    """
    n = 50 if ctx.qemu else 200
    con = boot()
    con.banner()
    capture(con, n, None if ctx.qemu else ctx.target.baud)
