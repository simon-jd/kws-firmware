import io

from kwshost import frame
from kwshost.sender import FrameSender


class FakeClock:
    """Monotonic clock in seconds; sleep() advances it, writes cost a little jittery time."""

    def __init__(self):
        self.t = 100.0
        self.n = 0

    def now(self):
        return self.t

    def sleep(self, dt):
        self.t += max(dt, 0.0) + 0.0002  # OS oversleep

    def on_write(self, nbytes):
        self.n += 1
        self.t += 0.0003 if self.n % 5 else 0.004  # occasional slow write (USB)


class Sink(io.RawIOBase):
    def __init__(self, clock):
        self.clock = clock
        self.buf = bytearray()
        self.times = []

    def write(self, b):
        self.times.append(self.clock.now())
        self.clock.on_write(len(b))
        self.buf += b
        return len(b)


def test_sender_cadence():
    clk = FakeClock()
    sink = Sink(clk)
    pcm = [0] * (160 * 1000)
    s = FrameSender(sink, period_s=0.010, clock=clk.now, sleep=clk.sleep)
    stats = s.send_pcm(pcm)
    assert stats.frames == 1000
    t0 = sink.times[0]
    worst = max(abs(t - (t0 + k * 0.010)) for k, t in enumerate(sink.times))
    assert worst <= 0.001 + 0.004 + 0.0003, "a slow write may delay one frame, never accumulate"
    late = [abs(t - (t0 + k * 0.010)) for k, t in enumerate(sink.times)]
    assert sorted(late)[len(late) // 2] < 0.001, "median schedule error < 1 ms (no drift)"
    assert abs(stats.duration_s - 9.99) < 0.01
    assert abs(stats.bytes_per_s - len(sink.buf) / stats.duration_s) < 1e-6
    out = frame.StreamDecoder().feed(bytes(sink.buf))
    assert [f.seq for f in out] == list(range(1000))


def test_sender_rate_and_seq_start():
    clk = FakeClock()
    sink = Sink(clk)
    s = FrameSender(sink, period_s=0.010 / 2, clock=clk.now, sleep=clk.sleep, seq0=0xFFFFFFFE)
    stats = s.send_pcm([1] * 160 * 4)
    seqs = [f.seq for f in frame.StreamDecoder().feed(bytes(sink.buf))]
    assert seqs == [0xFFFFFFFE, 0xFFFFFFFF, 0, 1]
    assert stats.frames == 4
