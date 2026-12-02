"""Paced frame sender for input path 2 (host -> device stream).

Frames are sent on an absolute schedule t0 + k * period, so a slow write delays at most one frame and
never accumulates drift. clock/sleep are injectable for tests.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from . import frame


@dataclass
class SendStats:
    frames: int = 0
    bytes: int = 0
    duration_s: float = 0.0
    late_max_s: float = 0.0  # worst lateness of a write vs its schedule

    @property
    def bytes_per_s(self) -> float:
        return self.bytes / self.duration_s if self.duration_s > 0 else 0.0


class FrameSender:
    """Paced wire frames with consecutive seqs from seq0.

    The device takes a frame more than one window (100 frames) behind the seq it expects as a new
    stream. A new sender from seq 0 is a restart only when the previous session sent more than 100
    frames; after a shorter one the device discards its frames as old until seq passes where the
    previous session stopped, then continues that stream. To start a new stream after a short
    session, reboot the device, or start seq0 more than 100 frames behind where the previous session
    stopped (modulo 2**32). A seq0 ahead of it is a hole: the frames in between count as lost.
    """

    def __init__(self, port, period_s: float = 0.010, clock=time.monotonic, sleep=time.sleep, seq0: int = 0):
        self.port = port
        self.period = period_s
        self.clock = clock
        self.sleep = sleep
        self.seq = seq0 & 0xFFFFFFFF

    def send_pcm(self, pcm, max_frames: int | None = None) -> SendStats:
        """Send pcm (int16 sequence) as 160-sample frames; a short tail is zero-padded."""
        st = SendStats()
        n = (len(pcm) + frame.SAMPLES - 1) // frame.SAMPLES
        if max_frames is not None:
            n = min(n, max_frames)
        t0 = first = last = None
        for k in range(n):
            chunk = list(pcm[k * frame.SAMPLES : (k + 1) * frame.SAMPLES])
            chunk += [0] * (frame.SAMPLES - len(chunk))
            if t0 is None:
                t0 = self.clock()
            due = t0 + k * self.period
            now = self.clock()
            if due > now:
                self.sleep(due - now)
                now = self.clock()
            st.late_max_s = max(st.late_max_s, now - due)
            data = frame.encode(frame.Frame(frame.TYPE_AUDIO, self.seq, int((now - t0) * 1e6), chunk))
            if first is None:
                first = now
            last = now
            self.port.write(data)
            self.seq = (self.seq + 1) & 0xFFFFFFFF
            st.frames += 1
            st.bytes += len(data)
        st.duration_s = (last - first) if st.frames > 1 else 0.0
        return st
