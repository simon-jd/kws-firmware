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

import time

import pytest
from checks import reboot_note, reboot_times
from kwsboard import record

pytestmark = [pytest.mark.m3]

BASE, NEXT, FAULT = "0.1.0", "0.1.1", "0.1.2"
SELFTEST_S = 90  # 30 windows at 100 ms plus model warm-up, with margin; a reboot adds MCUboot swap time


def _image(ctx, name):
    d = ctx.build_dir.parent / f"app-{name}"
    if not (d / "app/zephyr/zephyr.signed.bin").exists():
        pytest.skip(f"{d} not built (bash scripts/build.sh {name})")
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
        con.close()
    finally:
        ctx.target.flashed = None  # the board no longer holds the base image
