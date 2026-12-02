#!/usr/bin/env python3
"""Time one function call on the FRDM-MCXN947 with the DWT cycle counter, through the debugger (no firmware change).

    python scripts/invoke_cycles.py <build dir> [--runs N] [--symbol NAME] [--timeout S]

For an image that is already flashed (e.g. build/ref-neutron, the upstream tflm_neutron sample, which prints no
time): per run, reset and halt, enable DWT CYCCNT, break at the entry of NAME (default TFLM
`tflite::MicroInterpreter::Invoke()`), read CYCCNT, break at the return address, read CYCCNT again, and read
`SystemCoreClock`. The core runs freely between the two breakpoints and CYCCNT does not count while the core is
halted, so the difference is the call's cycles. One line per run, then min/median/max. Exit 0 when every run got both
breakpoints.
"""
from __future__ import annotations

import argparse
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

TARGET = "mcxn947"
INVOKE = "_ZN6tflite16MicroInterpreter6InvokeEv"
DEMCR, DWT_CTRL, DWT_CYCCNT = 0xE000EDFC, 0xE0001000, 0xE0001004
TRCENA, CYCCNTENA = 1 << 24, 1


def nm_path() -> str:
    sdk = os.environ.get("ZEPHYR_SDK_INSTALL_DIR", "")
    p = Path(sdk) / "gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-nm"
    return str(p) if p.exists() else "arm-zephyr-eabi-nm"


def symbols(nm_output: str, names: list[str]) -> dict[str, int]:
    """Addresses of `names` in `nm` output lines (`<hex addr> <type> <name>`). Missing names are left out."""
    found = {}
    for line in nm_output.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[2] in names:
            found[parts[2]] = int(parts[0], 16)
    return found


def cycles(start: int, end: int) -> int:
    """CYCCNT difference, modulo the 32-bit counter's wrap."""
    return (end - start) & 0xFFFFFFFF


def summary(values: list[int]) -> tuple[int, float, int]:
    return min(values), statistics.median(values), max(values)


def _wait_halt(target, timeout: float, halted) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if target.get_state() == halted:
            return True
        time.sleep(0.01)
    return False


def time_calls(t, entry: int, clk_addr: int | None, runs: int, timeout: float, halted) -> tuple[list[int], int | None]:
    """The runs on a connected target `t` (pyocd's target API; `halted` is its HALTED state). Returns the cycle
    count of each run that stopped at both breakpoints, and the last SystemCoreClock read (None without its address).
    A run that misses a breakpoint within `timeout` seconds is reported and left out."""
    got: list[int] = []
    clk = None
    for run in range(1, runs + 1):
        t.reset_and_halt()
        t.write32(DEMCR, t.read32(DEMCR) | TRCENA)
        t.write32(DWT_CTRL, t.read32(DWT_CTRL) | CYCCNTENA)
        t.set_breakpoint(entry)
        t.resume()
        if not _wait_halt(t, timeout, halted) or (t.read_core_register("pc") & ~1) != entry:
            print(f"run {run}: no stop at the entry within {timeout:g} s")
            t.remove_breakpoint(entry)
            continue
        ret = t.read_core_register("lr") & ~1
        c0 = t.read32(DWT_CYCCNT)
        t.remove_breakpoint(entry)
        t.set_breakpoint(ret)
        t.resume()
        ok = _wait_halt(t, timeout, halted) and (t.read_core_register("pc") & ~1) == ret
        c1 = t.read32(DWT_CYCCNT)
        t.remove_breakpoint(ret)
        if clk_addr is not None:
            clk = t.read32(clk_addr)
        if not ok:
            print(f"run {run}: no stop at the return address 0x{ret:08x} within {timeout:g} s")
            continue
        n = cycles(c0, c1)
        got.append(n)
        us = f" = {n / clk * 1e6:.1f} us" if clk else ""
        print(f"run {run}: {n} cycles{us} (SystemCoreClock {clk})")
    return got, clk


def verdict(symbol: str, got: list[int], runs: int, clk: int | None) -> int:
    """Print min/median/max; exit 0 only when every run was timed, 1 when some or all were not."""
    if not got:
        print(f"{symbol}: runs 0/{runs}")
        return 1
    lo, med, hi = summary(got)
    us = (lambda c: f" ({c / clk * 1e6:.1f} us)") if clk else (lambda c: "")
    print(f"{symbol}: runs {len(got)}/{runs}, cycles min {lo}{us(lo)} median {med:.0f}{us(med)} max {hi}{us(hi)}, "
          f"SystemCoreClock {clk}")
    return 0 if len(got) == runs else 1


def measure(elf: Path, symbol: str, runs: int, timeout: float) -> int:
    from pyocd.core.helpers import ConnectHelper
    from pyocd.core.target import Target

    out = subprocess.run([nm_path(), str(elf)], capture_output=True, text=True, check=True).stdout
    addr = symbols(out, [symbol, "SystemCoreClock"])
    if symbol not in addr:
        print(f"{symbol}: not in {elf}")
        return 2
    entry = addr[symbol] & ~1
    print(f"# {elf}: {symbol} at 0x{entry:08x}; SystemCoreClock at "
          f"{'0x%08x' % addr['SystemCoreClock'] if 'SystemCoreClock' in addr else 'n/a'}")
    opts = {"target_override": TARGET, "reset_type": "hardware"}
    with ConnectHelper.session_with_chosen_probe(blocking=False, options=opts) as session:
        if session is None:
            print("no probe")
            return 2
        got, clk = time_calls(session.target, entry, addr.get("SystemCoreClock"), runs, timeout,
                              Target.State.HALTED)
        session.target.reset()  # leave the image running
    return verdict(symbol, got, runs, clk)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("build_dir")
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--symbol", default=INVOKE)
    ap.add_argument("--timeout", type=float, default=20.0, help="seconds to wait for each breakpoint")
    a = ap.parse_args(argv)
    elf = Path(a.build_dir) / "zephyr" / "zephyr.elf"
    if not elf.exists():
        print(f"{elf}: not built")
        return 2
    return measure(elf, a.symbol, a.runs, a.timeout)


if __name__ == "__main__":
    sys.exit(main())
