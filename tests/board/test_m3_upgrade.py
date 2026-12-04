"""M3: upgrade and recovery with MCUboot (swap, test-then-confirm).

Images (bash scripts/build.sh <target>), siblings of --build-dir:
  frdm-mcuboot        0.1.0  the base image, flashed with the probe
  frdm-mcuboot-next   0.1.1  the good upgrade
  frdm-mcuboot-fault  0.1.2  signed and bootable, but CONFIG_KWS_SELFTEST_FAULT corrupts the label mapping

Flow:
  1. base boots, its self-test passes;
  2. 0.1.1 is uploaded over SMP and marked for test; after the reset it runs in test mode, passes its
     self-test on the known clip and confirms itself; it survives the next reset;
  3. 0.1.2 is uploaded the same way; it fails its self-test, does not confirm, reboots; MCUboot reverts
     to 0.1.1, which reports itself already confirmed (act=none).
"""
from __future__ import annotations

import asyncio
import re
import time

import pytest
from checks import (
    MCUBOOT_JUMP,
    SWAP_START,
    SwapCut,
    inference_change,
    inference_us,
    reboot_note,
    reboot_times,
    swap_cut,
)
from kwsboard import record

pytestmark = [pytest.mark.m3]

BASE, NEXT, FAULT = "0.1.0", "0.1.1", "0.1.2"
SELFTEST_S = 90  # 30 windows at 100 ms plus model warm-up, with margin; a reboot adds MCUboot swap time
# Inference time is compared over INF_SAMPLE_N R lines (one per 100 ms window when the image keeps up), read within
# INF_SAMPLE_S; a slow image prints fewer, so the wait is generous.
INF_SAMPLE_N, INF_SAMPLE_S = 10, 20.0
UPLOAD_CUT = 0.5  # test_reset_during_upload resets the board once the upload has passed this part of the image


def _image(ctx, name):
    d = ctx.build_dir.parent / f"app-{name}"
    if not (d / "app/zephyr/zephyr.signed.bin").exists():
        msg = f"{d} not built (bash scripts/build.sh {name})"
        # QEMU never runs the upgrade. On the board a missing image is a failed milestone.
        if ctx.qemu:
            pytest.skip(msg)
        pytest.fail(msg)
    return d


def _after_smp_reset(ctx, log_path, timeout=SELFTEST_S):
    """The console is reopened after smpmgr has reset the target: the banner may already be gone."""
    con = ctx.target.attach(log_path)
    return con, con.version(timeout=timeout)


def _note_reboot(con, label: str, t_action: float, action_done: float | None = None) -> None:
    """Host time from the reboot action to the V line and the decided U line.

    `<=` marks an upper bound: a line that came after a `kws version` / `kws selftest` request
    may be the reply, because the boot banner or the verdict printed before the console was
    reopened (after smpmgr's reset); and with `action_done` the action was a probe reset call
    that started at `t_action`, so the reset itself came later (checks.RebootTimes).
    """
    assert len(con.times) == len(con.lines)
    got = reboot_times(t_action, list(zip(con.times, con.lines)), con.requests, action_done)
    assert got is not None, (
        f"reboot {label}: no V line and decided U line after the action (last: {con.lines[-3:]})"
    )
    con.note(reboot_note(label, got))


def _last_verdict_time(con) -> float:
    """Host time of the latest decided U line (st=running is not a verdict)."""
    for arrived, line in zip(reversed(con.times), reversed(con.lines)):
        u = record(line, "U")
        if u is not None and u["st"] != "running":
            return arrived
    raise AssertionError(f"no decided U line in {con.lines[-3:]}")


def _inference_sample(con, label: str) -> list[int]:
    got: list[int] = []
    end = time.monotonic() + INF_SAMPLE_S
    while len(got) < INF_SAMPLE_N and time.monotonic() < end:
        line = con.readline(end - time.monotonic())
        if line is not None:
            got += inference_us([line])
    con.note(f"inference {label}: {len(got)} R lines, inf_us {min(got, default=0)}..{max(got, default=0)}")
    return got


def _check_inference(con, label: str, before: list[int]) -> None:
    err = inference_change(before, _inference_sample(con, label))
    assert err is None, f"{label}: {err}"


def test_selftest_verdict(ctx, boot):
    """The running image's self-test passes on the known clip; the shell re-prints the verdict."""
    con = boot()
    con.banner()
    u = con.selftest(SELFTEST_S)
    assert u["st"] == "pass", u
    con.command("kws selftest")
    again = con.selftest(30)
    assert again["st"] == "pass" and again["checked"] == u["checked"]
    if ctx.target.kind == "qemu":
        assert (u["bad"], u["act"]) == (0, "none"), u  # bit-exact features vs the host; no MCUboot


@pytest.mark.board_only
def test_upgrade_and_revert(ctx, boot, log_path):
    nxt, fault = _image(ctx, "frdm-mcuboot-next"), _image(ctx, "frdm-mcuboot-fault")
    ctx.target.flashed = None  # always start from a probe-flashed base image
    try:
        con = boot()
        v = con.banner()
        assert v["fw"] == BASE and v["slot"] == 0
        u = con.selftest(SELFTEST_S)
        assert u["st"] == "pass", u
        assert u["act"] in ("confirmed", "none"), u
        base_inf = _inference_sample(con, f"{BASE} before the upgrade")
        con.note(f"smp upgrade {nxt}")
        con.close()

        # good upgrade: test mode -> self-test -> confirmed
        ctx.target.smp("upgrade", str(nxt))
        t_upgrade = time.time()  # smpmgr has returned; the reset was the last step
        con, v = _after_smp_reset(ctx, log_path)
        assert v["fw"] == NEXT, v
        u = con.selftest(SELFTEST_S)
        assert (u["st"], u["act"], u.get("err")) == ("pass", "confirmed", 0), u
        _note_reboot(con, "smp-upgrade", t_upgrade)
        _check_inference(con, f"{NEXT} after the swap and its confirm", base_inf)
        con.close()

        # the confirmed upgrade survives a reset
        con = ctx.target.attach(log_path)
        t_reset = time.time()
        ctx.target.reset()  # pyocd starts, connects, resets: the reset is somewhere inside
        t_reset_done = time.time()
        v = con.banner(timeout=SELFTEST_S)
        assert v["fw"] == NEXT, v
        u = con.selftest(SELFTEST_S)
        assert u["act"] == "none"
        _note_reboot(con, "reset", t_reset, t_reset_done)
        con.note(f"smp upgrade {fault}")
        con.close()

        # faulty upgrade: fails its self-test, reboots unconfirmed, MCUboot reverts to NEXT
        ctx.target.smp("upgrade", str(fault))
        t_fault = time.time()
        con, v = _after_smp_reset(ctx, log_path)
        assert v["fw"] == FAULT, v
        u = con.selftest(SELFTEST_S)
        assert (u["st"], u["act"]) == ("fail", "reboot"), u
        _note_reboot(con, "fault", t_fault)
        t_revert = _last_verdict_time(con)  # the fail verdict is what reboots into the revert
        v = con.banner(timeout=SELFTEST_S)  # after the revert swap
        assert v["fw"] == NEXT, f"no revert: {v}"
        u = con.selftest(SELFTEST_S)
        assert (u["st"], u["act"]) == ("pass", "none"), u
        _note_reboot(con, "revert", t_revert)
        _check_inference(con, f"{NEXT} after the revert", base_inf)
        con.close()
    finally:
        ctx.target.flashed = None  # the board no longer holds the base image


@pytest.mark.board_only
def test_flash_erase_keeps_inference_speed(ctx, boot, log_path):
    """A flash operation of the running image (SMP `image erase 1`) leaves one inference as fast as before.

    The image management group skips the erase of an empty slot, so slot 1 must hold an image first:
    test_upgrade_and_revert leaves one there; otherwise the base image is uploaded and the board reset.
    """
    con = boot()
    con.banner()
    con.close()
    if not re.search(r"slot=1\b", ctx.target.smp("state")):
        ctx.target.smp("upload", str(ctx.build_dir))
        con = boot()  # a fresh boot after the upload's own flash writes
        con.banner()
        con.close()
    assert re.search(r"slot=1\b", ctx.target.smp("state")), "slot 1 is still empty"
    con = ctx.target.attach(log_path)
    before = _inference_sample(con, "before erase")
    con.note("smp erase")
    con.close()
    ctx.target.smp("erase")
    con = ctx.target.attach(log_path)
    _check_inference(con, "after erase", before)
    con.close()
    assert not re.search(r"slot=1\b", ctx.target.smp("state")), "slot 1 was not erased"


def _note_lines(con, label: str, text: str) -> None:
    for line in text.splitlines():
        if line.strip():
            con.note(f"{label}: {line.rstrip()}")


@pytest.mark.board_only
def test_reset_during_upload(ctx, boot, log_path):
    """A probe reset half way through an SMP upload: the running image boots again as it was, slot 1 holds no
    pending image, and a complete upgrade afterwards works."""
    nxt = _image(ctx, "frdm-mcuboot-next")
    ctx.target.flashed = None  # always start from a probe-flashed base image
    try:
        con = boot()
        v = con.banner()
        assert (v["fw"], v["slot"]) == (BASE, 0), v
        con.note(f"smp upload {nxt}, probe reset after {UPLOAD_CUT:.0%} of it")
        ctx.target.close()  # the transfer owns the serial port until the reset

        from scripts.smp_upload import upload_image

        class ResetDuringUpload(Exception):
            pass

        reset_times = []

        def interrupt(off, total):
            if off < UPLOAD_CUT * total:
                return
            assert off < total, "the complete image arrived before the probe reset"
            con.note(f"probe reset with {off} of {total} bytes acknowledged; no next request sent")
            reset_times.append(time.time())
            ctx.target.reset()
            reset_times.append(time.time())
            raise ResetDuringUpload

        image = (nxt / "app/zephyr/zephyr.signed.bin").read_bytes()
        with pytest.raises(ResetDuringUpload):
            asyncio.run(upload_image(image, ctx.target.port, ctx.target.baud, 2.0, 5, note=con.note,
                                     progress=interrupt))
        con.close()
        con = ctx.target.attach(log_path)
        v = con.version(SELFTEST_S)
        assert (v["fw"], v["slot"], v["img"]) == (BASE, 0, "confirmed"), v
        u = con.selftest(SELFTEST_S)
        assert (u["st"], u["act"]) == ("pass", "none"), u
        _note_reboot(con, "upload-cut", *reset_times)
        con.close()
        state = ctx.target.smp("state")
        con = ctx.target.attach(log_path)
        _note_lines(con, "smp state after the cut upload", state)
        assert "slot=0" in state and "pending=True" not in state, state
        con.note(f"smp upgrade {nxt} after the cut upload")
        con.close()

        ctx.target.smp("upgrade", str(nxt))
        t_upgrade = time.time()
        con, v = _after_smp_reset(ctx, log_path)
        assert v["fw"] == NEXT, v
        u = con.selftest(SELFTEST_S)
        assert (u["st"], u["act"], u.get("err")) == ("pass", "confirmed", 0), u
        _note_reboot(con, "smp-upgrade-after-cut", t_upgrade)
        con.close()
    finally:
        ctx.target.flashed = None


@pytest.mark.board_only
def test_reset_during_swap(ctx, boot, log_path):
    """A probe reset while MCUboot swaps a test image in: MCUboot resumes the swap, the new image runs its
    self-test and confirms itself."""
    nxt = _image(ctx, "frdm-mcuboot-next")
    ctx.target.flashed = None
    try:
        con = boot()
        v = con.banner()
        assert (v["fw"], v["slot"]) == (BASE, 0), v
        con.note(f"smp upload + test {nxt}")
        con.close()
        ctx.target.smp("upload", str(nxt))
        ctx.target.smp("test", str(nxt))

        # This reset starts the swap; the console is open, so MCUboot's lines are logged with host times.
        con = ctx.target.attach(log_path)
        con.note("probe reset: MCUboot starts the test swap")
        ctx.target.reset()
        line = con.read_until(lambda l: SWAP_START in l or MCUBOOT_JUMP in l, 60)[-1]
        assert SWAP_START in line, f"no test swap before chainload: {line}"
        t_cut = time.time()
        ctx.target.reset()  # lands somewhere inside this call (pyocd starts and connects first)
        t_cut_done = time.time()
        con.note(f"probe reset after the swap start line: reset_call_s={t_cut_done - t_cut:.3f}")
        v = con.banner(timeout=SELFTEST_S)
        u = con.selftest(SELFTEST_S)
        got = swap_cut(list(zip(con.times, con.lines)))
        if isinstance(got, SwapCut):
            con.note(f"swap cut: reset boot {got.boot_s - got.swap_s:.3f} s after the swap start; "
                     f"resumed={got.resumed}; jump {got.jump_s - got.boot_s:.3f} s after the reset boot; "
                     f"boots={got.boots}")
        else:
            con.note(f"swap not cut: {got}")
        assert isinstance(got, SwapCut), f"the reset did not land inside the swap: {got}"
        assert got.resumed and got.boots == 1, got
        _note_reboot(con, "swap-cut", t_cut, t_cut_done)
        assert (v["fw"], v["slot"], v["img"]) == (NEXT, 0, "test"), v
        assert (u["st"], u["act"], u.get("err")) == ("pass", "confirmed", 0), u
        con.close()
    finally:
        ctx.target.flashed = None
