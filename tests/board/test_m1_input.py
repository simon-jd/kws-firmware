"""M1: both input paths with accounting (Task 10)."""
from __future__ import annotations

import time

import pytest
from checks import invariants, invariants_all, labels, s_lines
from kwshost.cli import DEFAULT_BAUD  # CDC ACM ignores the line coding
from kwshost.constants import FRAME_SAMPLES, FRAMES_PER_S

pytestmark = pytest.mark.m1

FRAME = FRAME_SAMPLES  # samples per 10 ms frame


def test_timer_path(ctx, boot, expected):
    """Path 1: known clip from flash at 10 ms per frame, --duration seconds, no loss expected."""
    con = boot()
    v = con.banner()
    lines = con.collect(ctx.duration)
    s = con.stats()
    con.note(f"S {s}")
    assert not invariants(s), invariants(s)
    assert not invariants_all(con.lines), invariants_all(con.lines)
    assert s["lost"] == 0 and s["drop"] == 0, s
    assert s["hwm"] < v["slots"], (s, v)  # the ring never filled up
    c, err = labels(lines, expected)
    assert not err, err
    con.note(f"labels {c.matches}/{c.windows} max_score_diff {c.max_score_diff} hwm {s['hwm']}")


def _open_stream(ctx, boot):
    """Boot the stream image.

    Returns (console, stream tty, banner fields, time.monotonic() when the V line was read).
    QEMU's pty is the stream port. Returns only after `KWS I stream=ready`, so the
    caller does not write before RX is enabled. `banner_mono` stays the time the
    V line was read.
    """
    if not (ctx.stream_build_dir / "zephyr/zephyr.elf").exists():
        pytest.skip(f"stream image not built: {ctx.stream_build_dir} (scripts/build.sh frdm-stream)")
    con = boot(ctx.stream_build_dir)
    banner = con.banner(timeout=60)
    banner_mono = time.monotonic()
    port_name = None
    for _ in range(50):  # the CDC ACM device enumerates a moment after boot
        port_name = ctx.stream_port()
        if port_name:
            break
        time.sleep(0.2)
    if not port_name:
        pytest.fail("no stream tty (CDC ACM did not enumerate?): see scripts/board-detect.sh")
    con.stream_ready(timeout=60)  # the firmware's RX is on: only now may the host write
    return con, port_name, banner, banner_mono


def _stream_rate(ctx, rate: float) -> float:
    if ctx.qemu:
        # QEMU emulates one UART interrupt per byte (34 k/s at 1x) on top of soft-float inference and runs
        # out of host CPU near 1x; half rate keeps it within capacity. The board runs the real rate.
        return rate * 0.5
    return rate


def _stream_session(ctx, boot, clip_pcm, rate: float, seconds: float):
    import serial
    from kwshost.sender import FrameSender

    con, port_name, _, _ = _open_stream(ctx, boot)
    rate = _stream_rate(ctx, rate)
    frames = int(seconds * FRAMES_PER_S * rate)
    loops = (frames + len(clip_pcm) // FRAME - 1) // (len(clip_pcm) // FRAME)
    pcm = (clip_pcm * loops)[: frames * FRAME]
    with serial.Serial(port_name, DEFAULT_BAUD, timeout=0.1, write_timeout=5) as port:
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
    assert not invariants_all(con.lines, transport=True), invariants_all(con.lines, transport=True)
    assert s["rx_bad"] == 0 and s["rx_ovr"] == 0, s
    assert s["rx"] == st.frames, f"transport loss {st.frames - s['rx']} frames"
    if not ctx.qemu:
        assert s["drop"] == 0, s  # QEMU's pty delivers in bursts; the board must keep up at 1x
    c, err = labels(lines, expected)
    assert not err, err


def test_stream_restart_and_garbage(ctx, boot, clip_pcm, expected):
    """Session 1 is the clip, then garbage and a bad frame, then session 2 restarts at seq 0.

    Session 1 sends the whole clip once (1200 frames, seq 0..1199). Garbage bytes and one
    frame (seq 5000) with a flipped byte in its COBS body follow; that frame counts as
    rx_bad and is not fed. Session 2 is a new sender from seq 0 for 600 frames, so it is one
    restart and none of its frames are old. Labels of both sessions match
    expected_results.csv. A ring drop just before the host stops or restarts never becomes
    a hole, so lost == drop is not required.
    """
    import serial
    from kwshost import frame
    from kwshost.sender import FrameSender
    from kwshost.seqcheck import check_log

    con, port_name, _, _ = _open_stream(ctx, boot)
    rate = _stream_rate(ctx, 1.0)
    period = 0.010 / rate
    with serial.Serial(port_name, DEFAULT_BAUD, timeout=0.1, write_timeout=5) as port:
        s1 = FrameSender(port, period_s=period).send_pcm(clip_pcm)
        port.write(b"\x00garbage\x17\x42\x00")
        bad = bytearray(frame.encode(frame.Frame(frame.TYPE_AUDIO, 5000, 0, [1] * frame.SAMPLES)))
        bad[5] ^= 0xFF  # inside the COBS body: CRC (or COBS) check fails
        port.write(bytes(bad))
        s2 = FrameSender(port, period_s=period).send_pcm(clip_pcm, max_frames=600)
    con.note(f"sent {s1.frames}+{s2.frames} frames at {s1.bytes_per_s:.0f} B/s (rate {rate}x) on {port_name}")
    con.collect(3.0)
    s = con.stats()
    con.note(f"S {s}")
    sent = s1.frames + s2.frames
    c, err = labels(con.lines, expected)
    con.note(
        f"labels windows={c.windows} matches={c.matches} gap_windows={c.gap_windows} "
        f"max_score_diff={c.max_score_diff}"
    )
    assert s1.frames == 1200 and s2.frames == 600, (s1.frames, s2.frames)
    assert not err, err
    # session 1: windows 0..110 (seq 99..1199); session 2: windows 0..50 (seq 99..599)
    assert c.windows + c.gap_windows >= 111 + 51 - s["skip"], (
        f"too few windows: {c.windows + c.gap_windows} (skip {s['skip']})"
    )
    assert s["rx"] == sent, f"transport loss {sent - s['rx']} frames"
    assert not invariants(s, transport=True), invariants(s, transport=True)
    errs = check_log(s_lines(con.lines), "stream", sent=sent)
    assert not errs, errs
    assert s["rx_bad"] >= 1, "the broken frame was not counted as rx_bad"
    assert s["rst"] == 1 and s["old"] == 0, f"second session: rst={s['rst']} old={s['old']} (want 1, 0)"


def _pcm_for_seqs(clip_pcm, seq0: int, nframes: int) -> list[int]:
    """nframes of pcm; the frame with seq seq0+k carries clip frame (seq0+k) mod the clip."""
    nclip = len(clip_pcm) // FRAME
    pcm: list[int] = []
    for k in range(nframes):
        src = (seq0 + k) % nclip
        pcm.extend(clip_pcm[src * FRAME : (src + 1) * FRAME])
    return pcm


def _r_seq(line: str) -> int | None:
    i = line.find("KWS R ")
    if i < 0:
        return None
    s = line.find("seq=", i)
    if s < 0:
        return None
    s += 4
    e = s
    while e < len(line) and line[e].isdigit():
        e += 1
    return int(line[s:e]) if e > s else None


def _partition_results(lines: list[str], hole_seq: int) -> list[list[str]]:
    """Split one boot's log at the hole and at every restart.

    The first R line with seq >= hole_seq starts the post-hole part; after that, an R line whose
    seq is below the previous R line's starts a new part (a restart). Lines stay in order.
    """
    parts: list[list[str]] = [[]]
    last = None
    for line in lines:
        seq = _r_seq(line)
        if seq is not None:
            if last is not None and (seq < last or (len(parts) == 1 and seq >= hole_seq)):
                parts.append([])
            last = seq
        parts[-1].append(line)
    return parts


def test_stream_alignment(ctx, boot, clip_pcm, expected):
    """Column phase follows seq across an odd start, a 101-frame hole and two restarts.

    One boot, four segments. Frame seq s carries clip frame s % 1200.
    - Session 1 starts on an odd seq and has a hole of exactly 101 seqs (one more than the
      silence fill covers). Its last seq is even, so the column phase it leaves behind ends
      columns on even seqs after a restart at seq 0.
    - Session 2 restarts at seq 0, so the front end must be reset or re-aligned on the restart.
    - Session 3 restarts on an odd seq after session 2 ended on an odd seq, so resetting the
      front end without aligning it is also off by one frame. QEMU loses frames at the very
      start of a boot, and that hole re-aligns session 1 by itself; session 3 is the odd start
      that QEMU can check. On the board session 1 checks it as well.
    Every non-gap window matches expected_results.csv. Lost frames become gap windows and are
    not scored, and the windows after them still have to line up.
    """
    import serial
    from kwshost.sender import FrameSender

    n_odd, n_after, n_restart, n_odd_restart = 501, 500, 400, 400
    seq_odd = 7
    seq_after = seq_odd + n_odd + 101  # hole of 101: next seq = last + 102
    seq_odd_restart = 201  # more than one window behind session 2's next seq: a restart
    assert seq_after - (seq_odd + n_odd) == 101
    assert (seq_after + n_after - 1) % 2 == 0 and (n_restart - 1) % 2 == 1 and seq_odd_restart % 2 == 1
    assert seq_odd_restart < n_restart - 100

    con, port_name, _, _ = _open_stream(ctx, boot)
    rate = _stream_rate(ctx, 1.0)
    period = 0.010 / rate
    segments = (
        (seq_odd, n_odd),
        (seq_after, n_after),
        (0, n_restart),
        (seq_odd_restart, n_odd_restart),
    )
    with serial.Serial(port_name, DEFAULT_BAUD, timeout=0.1, write_timeout=5) as port:
        sent = []
        for seq0, nframes in segments:
            st = FrameSender(port, period_s=period, seq0=seq0).send_pcm(_pcm_for_seqs(clip_pcm, seq0, nframes))
            sent.append(st.frames)
    con.note(f"alignment sent {sent} from seq {[seq0 for seq0, _ in segments]} at {rate}x on {port_name}")
    lines = con.collect(3.0)
    s = con.stats()
    con.note(f"S {s}")
    assert not invariants(s, transport=True), invariants(s, transport=True)
    assert not invariants_all(con.lines, transport=True), invariants_all(con.lines, transport=True)

    names = ("odd-start", "after-hole", "after-restart", "odd-restart")
    parts = _partition_results(lines, seq_after)
    assert len(parts) == len(names), f"expected {len(names)} parts of R lines, got {len(parts)}"
    failed = []
    for name, part in zip(names, parts, strict=True):
        c, err = labels(part, expected)
        con.note(f"{name}: windows {c.windows} matches {c.matches} "
                 f"max_score_diff {c.max_score_diff} mismatches {len(c.mismatches)} gaps {c.gap_windows}")
        if c.windows < 20 or err:
            failed.append(
                f"{name}: windows={c.windows} matches={c.matches} max_score_diff={c.max_score_diff} "
                f"mismatches={len(c.mismatches)} first={sorted(c.mismatches)[:5]} "
                f"gaps={c.gap_windows} err={err}"
            )
    assert not failed, failed


def test_timestamps_after_idle(ctx, boot, clip_pcm):
    """t_res stays on the boot timeline across an idle longer than one 32-bit cycle wrap.

    clk on the V line is cycles per second, so that counter wraps every 2**32/clk seconds
    (about 29 s at 150 MHz, about 172 s at 25 MHz). The stream consumer blocks until the first
    frame. After one wrap plus 5 s with nothing sent and no shell command, `kernel uptime`
    (k_uptime_get(), counted in ticks, so not limited by the 32-bit cycle count) reads the
    target's own clock. Every R line of the stream that follows has to sit between that uptime
    and the uptime read after the stream: t_last and t_res are microseconds since boot, and
    t_last <= t_res. The uptime before the stream must itself cover one wrap, or the idle did
    not test anything.

    On the board the cycle clock also matches the host: the first t_res is at least the idle,
    and at most the host time since the banner plus 3 s (the banner is a few seconds after
    boot). On QEMU, icount jumps an idle guest to the next timer deadline, so guest time runs
    far ahead of the host stopwatch and only the uptime bounds apply. The QEMU self-test skips
    this unless KWS_SELFTEST_SLOW=1.
    """
    import os
    import re
    import serial
    from kwshost.results import parse_lines
    from kwshost.sender import FrameSender

    if ctx.qemu and os.environ.get("KWS_SELFTEST_SLOW") != "1":
        pytest.skip("QEMU idle is one cycle-counter wrap (about 172 s); set KWS_SELFTEST_SLOW=1 to run")

    uptime_re = re.compile(r"Uptime: (\d+) ms")

    def uptime_us() -> int:
        con.command("kernel uptime")
        line = con.read_until(lambda l: uptime_re.search(l) is not None, 10)[-1]
        return int(uptime_re.search(line).group(1)) * 1000

    con, port_name, banner, banner_mono = _open_stream(ctx, boot)
    clk = banner["clk"]
    wrap_s = 2**32 / clk
    idle_s = wrap_s + 5.0
    con.note(f"clk={clk} wrap={wrap_s:.3f}s idle={idle_s:.3f}s, sending nothing")
    time.sleep(idle_s)
    up0 = uptime_us()
    assert up0 > wrap_s * 1_000_000, f"uptime {up0} us after the idle is under one wrap ({wrap_s:.3f} s)"

    nframes = 300
    rate = _stream_rate(ctx, 1.0)
    with serial.Serial(port_name, DEFAULT_BAUD, timeout=0.1, write_timeout=5) as port:
        sender = FrameSender(port, period_s=0.010 / rate, seq0=0)
        st = sender.send_pcm(_pcm_for_seqs(clip_pcm, 0, nframes))
    con.note(f"sent {st.frames} frames from seq 0 at {rate}x on {port_name}")
    lines = con.collect(3.0)
    elapsed_s = time.monotonic() - banner_mono
    up1 = uptime_us()
    rs = parse_lines(lines).r
    assert rs, "no R line after the stream"
    first = rs[0]
    con.note(
        f"uptime {up0} us before the stream, {up1} us after; first t_last={first['t_last']} "
        f"t_res={first['t_res']}; host_elapsed {elapsed_s:.3f}s windows {len(rs)}"
    )
    late = [r for r in rs if r["t_last"] > r["t_res"]]
    assert not late, late
    out = [r for r in rs if not up0 <= r["t_last"] <= r["t_res"] <= up1]
    assert not out, (
        f"R lines outside the uptime span [{up0}, {up1}] us (idle {idle_s:.3f}s, "
        f"host_elapsed {elapsed_s:.3f}s): {out[:3]}"
    )
    if not ctx.qemu:
        assert first["t_res"] >= idle_s * 1_000_000, (first["t_res"], idle_s)
        limit_us = (elapsed_s + 3.0) * 1_000_000
        assert first["t_res"] <= limit_us, (
            f"t_res {first['t_res']} us > host elapsed {elapsed_s:.3f}s + 3s ({limit_us:.0f} us)"
        )


@pytest.mark.board_only
def test_stream_2x(ctx, boot, clip_pcm):
    """Path 2 at 2x for 10 s: shows where loss happens. Transport loss = sent - rx; ring loss = drop."""
    con, st, lines, s = _stream_session(ctx, boot, clip_pcm, 2.0, 10.0)
    transport = st.frames - s["rx"]
    con.note(f"2x: sent {st.frames} transport_loss {transport} ring_drop {s['drop']} skip {s['skip']} "
             f"rx_bad {s['rx_bad']} rx_ovr {s['rx_ovr']}")
    assert not invariants(s, transport=True), invariants(s, transport=True)
    assert not invariants_all(con.lines, transport=True), invariants_all(con.lines, transport=True)
    assert transport >= 0
