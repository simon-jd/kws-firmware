"""M1: both input paths with accounting (Task 10)."""
from __future__ import annotations

import time

import pytest
from checks import invariants, labels

pytestmark = pytest.mark.m1


def test_timer_path(ctx, boot, expected):
    """Path 1: known clip from flash at 10 ms per frame, --duration seconds, no loss expected."""
    con = boot()
    v = con.banner()
    lines = con.collect(ctx.duration)
    s = con.stats()
    con.note(f"S {s}")
    assert not invariants(s), invariants(s)
    assert s["lost"] == 0 and s["drop"] == 0, s
    assert s["hwm"] < v["slots"], (s, v)  # the ring never filled up
    c, err = labels(lines, expected)
    assert not err, err
    con.note(f"labels {c.matches}/{c.windows} max_score_diff {c.max_score_diff} hwm {s['hwm']}")


def _stream_session(ctx, boot, clip_pcm, rate: float, seconds: float):
    import serial
    from kwshost.sender import FrameSender

    if not (ctx.stream_build_dir / "zephyr/zephyr.elf").exists():
        pytest.skip(f"stream image not built: {ctx.stream_build_dir} (scripts/build.sh frdm-stream)")
    con = boot(ctx.stream_build_dir)
    con.banner(timeout=60)
    port_name = None
    for _ in range(50):  # the CDC ACM device enumerates a moment after boot
        port_name = ctx.stream_port()
        if port_name:
            break
        time.sleep(0.2)
    if not port_name:
        pytest.fail("no stream tty (CDC ACM did not enumerate?): see scripts/board-detect.sh")
    if ctx.qemu:
        # QEMU emulates one UART interrupt per byte (34 k/s at 1x) on top of soft-float inference and runs
        # out of host CPU near 1x; half rate keeps it within capacity. The board runs the real rate.
        rate *= 0.5
    frames = int(seconds * 100 * rate)
    loops = (frames + len(clip_pcm) // 160 - 1) // (len(clip_pcm) // 160)
    pcm = (clip_pcm * loops)[: frames * 160]
    with serial.Serial(port_name, 1_000_000, timeout=0.1, write_timeout=5) as port:
        st = FrameSender(port, period_s=0.010 / rate).send_pcm(pcm)
    con.note(f"sent {st.frames} frames at {st.bytes_per_s:.0f} B/s (rate {rate}x) on {port_name}")
    lines = con.collect(3.0)
    s = con.stats()
    con.note(f"S {s}")
    return con, st, lines, s


def test_stream_path(ctx, boot, clip_pcm, expected):
    """Path 2: host stream at 100 frames/s: every frame arrives, is processed, labels match."""
    con, st, lines, s = _stream_session(ctx, boot, clip_pcm, 1.0, ctx.duration)
    assert not invariants(s, transport=True), invariants(s, transport=True)
    assert s["rx_bad"] == 0 and s["rx_ovr"] == 0, s
    assert s["rx"] == st.frames, f"transport loss {st.frames - s['rx']} frames"
    if not ctx.qemu:
        assert s["drop"] == 0, s  # QEMU's pty delivers in bursts; the board must keep up at 1x
    c, err = labels(lines, expected)
    assert not err, err


@pytest.mark.board_only
def test_stream_2x(ctx, boot, clip_pcm):
    """Path 2 at 2x for 10 s: shows where loss happens. Transport loss = sent - rx; ring loss = drop."""
    con, st, lines, s = _stream_session(ctx, boot, clip_pcm, 2.0, 10.0)
    transport = st.frames - s["rx"]
    con.note(f"2x: sent {st.frames} transport_loss {transport} ring_drop {s['drop']} skip {s['skip']} "
             f"rx_bad {s['rx_bad']} rx_ovr {s['rx_ovr']}")
    assert not invariants(s, transport=True), invariants(s, transport=True)
    assert transport >= 0
