"""M0: the image boots on its own and runs the known clip (Task 9)."""
from __future__ import annotations

import re
import zlib
from datetime import datetime, timedelta, timezone

import pytest
from checks import labels
from kwsboard import ROOT, timer_uptime_s

pytestmark = pytest.mark.m0


def app_version() -> str:
    t = (ROOT / "app/VERSION").read_text()
    return ".".join(re.search(rf"^{k}\s*=\s*(\d+)", t, re.M).group(1)
                    for k in ("VERSION_MAJOR", "VERSION_MINOR", "PATCHLEVEL"))


VERSION = app_version()
CLIP_CRC = f"{zlib.crc32((ROOT / 'app/audio/clip.bin').read_bytes()):08x}"


def test_banner(ctx, boot):
    v = boot().banner()
    assert v["fw"] == VERSION
    assert re.fullmatch(r"[0-9a-f]{7,40}(-dirty)?|unknown", v["git"]), v["git"]
    assert v["clk"] > 0
    # The timer path replays the audio partition (QEMU: the embedded copy); it must hold app/audio/clip.bin.
    assert v["clip"] == CLIP_CRC, (
        f"clip={v['clip']}, app/audio/clip.bin is {CLIP_CRC}: program the audio partition "
        "(scripts/flash.sh --clip-only, or board-test.sh without --no-flash/--no-flash-clip)")
    assert v["slots"] >= 2, v
    if ctx.qemu:
        assert v["slot"] == -1 and v["img"] == "none"
    else:
        # MCUboot image: runs from the primary slot, confirmed after the first successful boot (Task 12)
        assert v["slot"] == 0 and v["img"] in ("confirmed", "test"), v


def test_first_results(ctx, boot, expected):
    con = boot()
    con.banner()
    # window 0 ends at frame 99: about 1 s after start on the board (QEMU icount runs faster)
    lines = con.read_until(lambda l: "KWS R w=19 " in l, timeout=60)
    first = next(l for l in lines if "KWS R " in l)
    assert "w=0 seq=99 " in first, first
    c, err = labels(lines, expected)
    assert not err, err
    assert c.windows >= 15


@pytest.mark.board_only
def test_reset_without_host_load(ctx, boot):
    """Cold start from flash: reset with no flashing; the same version comes back from flash alone.

    A true power cycle (unplug) is done by hand: docs/results/m0.md records whether one was done.
    """
    v1 = boot().banner()
    v2 = boot().banner()
    assert (v1["fw"], v1["git"], v1["slot"]) == (v2["fw"], v2["git"], v2["slot"])


R_SEQ = re.compile(r"KWS R w=\d+ seq=(\d+) ")


@pytest.mark.board_only
@pytest.mark.attach
def test_running_image_after_power_cycle(ctx, log_path):
    """Cold start: after the board was unplugged and plugged back in by hand, attach with no flash and no reset
    (`--attach`). The image that runs came from flash alone; the newest frame number says how long it has run."""
    con = ctx.target.attach(log_path)
    try:
        con.note("attach: no flash, no reset (run after unplugging and replugging the board)")
        line = con.read_until(lambda l: R_SEQ.search(l) is not None, timeout=10)[-1]
        seq = int(R_SEQ.search(line).group(1))
        up = timer_uptime_s(seq)
        started = datetime.now(timezone.utc) - timedelta(seconds=up)
        con.note(f"frame {seq}: the timer path has run {up:.0f} s, so it started about {started:%Y-%m-%dT%H:%M:%SZ}")
        v = con.version()
        assert v["fw"] == VERSION, v
        assert v["slot"] == 0 and v["img"] == "confirmed", v
        assert str(v["clip"]) == CLIP_CRC, v
    finally:
        con.close()
        ctx.target.close()
