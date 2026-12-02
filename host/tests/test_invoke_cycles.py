"""scripts/invoke_cycles.py without a probe: symbol lookup, counter wrap, summary, missing build, and the timing
loop (`time_calls`, `verdict`) against a simulated pyocd target."""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("invoke_cycles", ROOT / "scripts" / "invoke_cycles.py")
ic = importlib.util.module_from_spec(_spec)
sys.modules["invoke_cycles"] = ic
_spec.loader.exec_module(ic)

NM = """\
10004cb4 T _ZN6tflite16MicroInterpreter6InvokeEv
10004d00 t _ZN6tflite16MicroInterpreter6InvokeEv.part.0
300176a4 D SystemCoreClock
         U memcpy
10000400 T main
"""


def test_symbols_finds_exact_names_only():
    got = ic.symbols(NM, [ic.INVOKE, "SystemCoreClock", "absent"])
    assert got == {ic.INVOKE: 0x10004CB4, "SystemCoreClock": 0x300176A4}


def test_cycles_wraps_at_32_bits():
    assert ic.cycles(100, 843_643) == 843_543
    assert ic.cycles(0xFFFF_FFF0, 0x10) == 0x20


def test_summary_min_median_max():
    assert ic.summary([843_545, 843_543, 843_543]) == (843_543, 843_543, 843_545)
    assert ic.summary([1, 2, 3, 4]) == (1, 2.5, 4)


def test_unbuilt_dir_exits_2_without_a_probe(tmp_path, capsys):
    assert ic.main([str(tmp_path)]) == 2
    assert "not built" in capsys.readouterr().out


ENTRY, RET, CLK_ADDR, CLK = 0x10004CB4, 0x10001F2A, 0x300176A4, 150_000_000
OTHER_CALL = 777  # cycles from a halt inside an ordinary function to its return
HALTED, RUNNING = "halted", "running"


class FakeTarget:
    """A core that, once resumed from reset, reaches ENTRY (lr = RET | 1) after `pre` cycles and then RET after the
    run's call cycles. It halts at a set breakpoint; CYCCNT counts only while running and only when DEMCR.TRCENA
    and DWT_CTRL.CYCCNTENA are set. Runs listed in `miss_entry`/`miss_return` never reach that point. A run listed in
    `halt_elsewhere` as {run: (phase, pc)} halts at that pc instead, half way to the point of that phase ("entry" or
    "return"), the way a fault caught by the debugger or another debug halt would stop the core; lr is then an
    exception return value. As {run: (phase, pc, lr)} it halts in an ordinary function whose return address is lr:
    resumed with a breakpoint there, the core returns to it after `OTHER_CALL` cycles and halts."""

    def __init__(self, calls, starts=None, miss_entry=(), miss_return=(), halt_elsewhere=None, pre=12_345):
        self.calls, self.starts, self.pre = list(calls), list(starts or [0] * len(calls)), pre
        self.miss_entry, self.miss_return = set(miss_entry), set(miss_return)
        self.halt_elsewhere = dict(halt_elsewhere or {})
        self.run = 0
        self.mem = {CLK_ADDR: CLK}
        self.bps: set[int] = set()
        self.set_calls: list[int] = []
        self.state, self.pc, self.lr = HALTED, 0, 0
        self.returns_to = None

    def reset_and_halt(self):
        self.run += 1
        self.mem.update({ic.DEMCR: 0, ic.DWT_CTRL: 0x40000000, ic.DWT_CYCCNT: self.starts[self.run - 1]})
        self.state, self.pc, self.lr = HALTED, 0x10000400, 0xFFFFFFFF
        self.returns_to = None

    def read32(self, a):
        return self.mem[a]

    def write32(self, a, v):
        self.mem[a] = v

    def set_breakpoint(self, a):
        self.bps.add(a)
        self.set_calls.append(a)

    def remove_breakpoint(self, a):
        self.bps.discard(a)

    def _tick(self, n):
        if self.mem[ic.DEMCR] & ic.TRCENA and self.mem[ic.DWT_CTRL] & ic.CYCCNTENA:
            self.mem[ic.DWT_CYCCNT] = (self.mem[ic.DWT_CYCCNT] + n) & 0xFFFFFFFF

    def _halt_elsewhere(self, phase, cycles):
        where = self.halt_elsewhere.get(self.run)
        if where is None or where[0] != phase:
            return False
        self._tick(cycles // 2)
        lr = where[2] if len(where) > 2 else 0xFFFFFFF9  # default lr: an exception return value
        self.state, self.pc, self.lr = HALTED, where[1], lr
        self.returns_to = (lr & ~1) if lr & 0xF0000000 != 0xF0000000 else None
        del self.halt_elsewhere[self.run]  # once per run
        return True

    def resume(self):
        self.state = RUNNING
        ret, self.returns_to = self.returns_to, None
        if ret is not None and ret in self.bps:  # an ordinary function returns to its caller
            self._tick(OTHER_CALL)
            self.state, self.pc = HALTED, ret
            return
        if self.pc != ENTRY:  # on to the entry
            if self._halt_elsewhere("entry", self.pre):
                return
            if ENTRY in self.bps and self.run not in self.miss_entry:
                self._tick(self.pre)
                self.state, self.pc, self.lr = HALTED, ENTRY, RET | 1
        else:  # on to the return address
            if self._halt_elsewhere("return", self.calls[self.run - 1]):
                return
            if RET in self.bps and self.run not in self.miss_return:
                self._tick(self.calls[self.run - 1])
                self.state, self.pc = HALTED, RET

    def get_state(self):
        return self.state

    def read_core_register(self, name):
        return {"pc": self.pc | 1, "lr": self.lr}[name]


def test_time_calls_counts_cycles_between_entry_and_return(capsys):
    t = FakeTarget([843_543, 843_545, 843_543], starts=[0, 0xFFFF_0000, 7])  # run 2 wraps CYCCNT
    got, clk = ic.time_calls(t, ENTRY, CLK_ADDR, 3, 0.05, HALTED)
    assert got == [843_543, 843_545, 843_543]
    assert clk == CLK
    assert t.set_calls == [ENTRY, RET] * 3  # the second breakpoint is the return address, from lr
    assert not t.bps  # both breakpoints removed every run
    out = capsys.readouterr().out
    assert "run 1: 843543 cycles = 5623.6 us (SystemCoreClock 150000000)" in out
    assert ic.verdict(ic.INVOKE, got, 3, clk) == 0
    assert "runs 3/3, cycles min 843543 (5623.6 us) median 843543 (5623.6 us) max 843545" in capsys.readouterr().out


def test_a_run_that_misses_a_breakpoint_is_left_out_and_fails_the_verdict(capsys):
    t = FakeTarget([10, 20, 30, 40], miss_entry={1}, miss_return={3})
    got, clk = ic.time_calls(t, ENTRY, CLK_ADDR, 4, 0.05, HALTED)
    assert got == [20, 40]
    out = capsys.readouterr().out
    assert "run 1: no stop at the entry within 0.05 s" in out
    assert f"run 3: no stop at the return address 0x{RET:08x} within 0.05 s" in out
    assert not t.bps
    assert ic.verdict(ic.INVOKE, got, 4, clk) == 1
    assert "runs 2/4" in capsys.readouterr().out


FAULT = 0x10000A3C  # a HardFault handler, say: the debugger can halt there (vector catch) or anywhere else


def test_a_halt_away_from_the_breakpoints_is_not_timed(capsys):
    # run 2 halts before reaching the entry, run 3 inside the call: neither is a timed call, whatever CYCCNT says
    t = FakeTarget([10, 20, 30_000, 40], halt_elsewhere={2: ("entry", FAULT), 3: ("return", FAULT)})
    got, clk = ic.time_calls(t, ENTRY, CLK_ADDR, 4, 0.05, HALTED)
    assert got == [10, 40]
    out = capsys.readouterr().out
    assert "run 2: no stop at the entry within 0.05 s" in out
    assert f"run 3: no stop at the return address 0x{RET:08x} within 0.05 s" in out
    assert "15000 cycles" not in out  # run 3's partial count
    assert not t.bps
    assert ic.verdict(ic.INVOKE, got, 4, clk) == 1
    # run 2 missed the entry, so it never sets a return breakpoint (from an lr that is not Invoke's caller)
    assert t.set_calls == [ENTRY, RET, ENTRY, ENTRY, RET, ENTRY, RET]


CALLER, OTHER = 0x10002E10, 0x10003B00  # an ordinary function OTHER, called from CALLER


def test_a_halt_in_an_ordinary_function_before_the_entry_is_not_timed(capsys):
    # run 2 halts in OTHER on the way to the entry; lr is a real return address the core would reach if resumed.
    # Timing from there to that return would be a call, just not Invoke's: the run is a miss.
    t = FakeTarget([10, 20, 30], halt_elsewhere={2: ("entry", OTHER, CALLER | 1)})
    got, clk = ic.time_calls(t, ENTRY, CLK_ADDR, 3, 0.05, HALTED)
    assert got == [10, 30]
    out = capsys.readouterr().out
    assert "run 2: no stop at the entry within 0.05 s" in out
    assert f"{OTHER_CALL} cycles" not in out
    assert "return address" not in out  # no second breakpoint was tried for run 2
    assert t.set_calls == [ENTRY, RET, ENTRY, ENTRY, RET]
    assert not t.bps
    assert ic.verdict(ic.INVOKE, got, 3, clk) == 1


def test_breakpoints_are_removed_when_the_last_run_misses_one():
    for kw in ({"miss_entry": {2}}, {"halt_elsewhere": {2: ("entry", FAULT)}},
               {"miss_return": {2}}, {"halt_elsewhere": {2: ("return", FAULT)}}):
        t = FakeTarget([10, 20], **kw)
        got, _ = ic.time_calls(t, ENTRY, CLK_ADDR, 2, 0.05, HALTED)
        assert got == [10], kw
        assert not t.bps, kw


def test_no_timed_run_fails_and_no_clock_address_gives_no_time(capsys):
    t = FakeTarget([10], miss_entry={1})
    got, clk = ic.time_calls(t, ENTRY, None, 1, 0.05, HALTED)
    assert (got, clk) == ([], None)
    assert not t.bps
    assert ic.verdict(ic.INVOKE, got, 1, clk) == 1
    t = FakeTarget([10])
    got, clk = ic.time_calls(t, ENTRY, None, 1, 0.05, HALTED)
    assert (got, clk) == ([10], None)
    assert "run 1: 10 cycles (SystemCoreClock None)" in capsys.readouterr().out
