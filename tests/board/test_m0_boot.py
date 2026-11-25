"""M0: the image boots on its own and runs the known clip (Task 9)."""
from __future__ import annotations

import re

import pytest
from checks import labels
from kwsboard import ROOT

pytestmark = pytest.mark.m0


def app_version() -> str:
    t = (ROOT / "app/VERSION").read_text()
    return ".".join(re.search(rf"^{k}\s*=\s*(\d+)", t, re.M).group(1)
                    for k in ("VERSION_MAJOR", "VERSION_MINOR", "PATCHLEVEL"))


VERSION = app_version()


def test_banner(ctx, boot):
    v = boot().banner()
    assert v["fw"] == VERSION
    assert re.fullmatch(r"[0-9a-f]{7,40}(-dirty)?|unknown", str(v["git"])), v["git"]
    assert v["clk"] > 0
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
