"""End-to-end check of the stream input path on QEMU (build: `bash scripts/build.sh qemu-m33-stream`).

    bash scripts/qemu-stream.sh [build dir]

QEMU's uart1 is a host pty (mps2 board.cmake); the app reads wire frames from it. This script
  1. starts QEMU, finds the pty in QEMU's output, waits for the KWS V banner,
     then for `KWS I stream=ready` before writing;
  2. session 1: streams the known clip once (1200 frames, seq 0..1199) at 10 ms per frame;
  3. writes garbage bytes and a frame with a broken CRC (must be counted as rx_bad, never fed);
  4. session 2: a new sender from seq 0 again (must be a stream restart, not 600 'old' frames);
  5. asks for `kws stats` on the console and checks the R and S lines.
Console log: build/logs/qemu-stream.log. Exit 0 when every check passes.
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))

import serial  # noqa: E402

from kwshost import frame  # noqa: E402
from kwshost.compare import compare, load_expected  # noqa: E402
from kwshost.sender import FrameSender  # noqa: E402

LOG = ROOT / "build/logs/qemu-stream.log"
PTY_RE = re.compile(r"char device redirected to (/dev/pts/\d+) \(label hostS0\)")
S_RE = re.compile(r"KWS S (.*)")


def wait_for(pattern: re.Pattern, timeout: float, start: int = 0) -> re.Match:
    end = time.time() + timeout
    while time.time() < end:
        m = pattern.search(LOG.read_text(errors="replace"), start)
        if m:
            return m
        time.sleep(0.1)
    raise TimeoutError(f"{pattern.pattern!r} not seen in {LOG} within {timeout}s")


def stop(build: Path, proc: subprocess.Popen) -> None:
    pidfile = build / "qemu.pid"
    if pidfile.exists() and pidfile.read_text().strip():
        try:
            os.kill(int(pidfile.read_text()), signal.SIGTERM)
        except ProcessLookupError:
            pass
        pidfile.unlink(missing_ok=True)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


def main() -> int:
    build = ROOT / (sys.argv[1] if len(sys.argv) > 1 else "build/app-qemu-m33-stream")
    raw = (ROOT / "app/audio/clip.bin").read_bytes()
    pcm = [int.from_bytes(raw[i : i + 2], "little", signed=True) for i in range(0, len(raw), 2)]
    expected = load_expected(ROOT / "app/audio/expected_results.csv")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "w") as log:
        proc = subprocess.Popen(["west", "build", "-d", str(build), "-t", "run"], cwd=ROOT,
                                stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT)
    errors: list[str] = []
    try:
        pty = wait_for(PTY_RE, 60).group(1)
        wait_for(re.compile(r"KWS V "), 60)
        wait_for(re.compile(r"KWS I stream=ready"), 60)
        with serial.Serial(pty, timeout=0.1, write_timeout=5) as port:
            s1 = FrameSender(port).send_pcm(pcm)
            port.write(b"\x00garbage\x17\x42\x00")
            bad = bytearray(frame.encode(frame.Frame(frame.TYPE_AUDIO, 5000, 0, [1] * frame.SAMPLES)))
            bad[5] ^= 0xFF  # inside the COBS body: CRC (or COBS) check fails
            port.write(bytes(bad))
            s2 = FrameSender(port).send_pcm(pcm, max_frames=600)
            time.sleep(3.0)
        mark = len(LOG.read_text(errors="replace"))
        proc.stdin.write(b"kws stats\r")
        proc.stdin.flush()
        s_line = wait_for(S_RE, 30, mark).group(1)
        time.sleep(0.5)
    finally:
        stop(build, proc)

    lines = LOG.read_text(errors="replace").splitlines()
    s = {k: int(v) for k, v in re.findall(r"(\w+)=(-?\d+)", s_line)}
    sent = s1.frames + s2.frames
    c = compare(lines, expected)
    print(f"sent {s1.frames}+{s2.frames} frames ({s1.bytes_per_s:.0f} B/s); "
          f"windows={c.windows} matches={c.matches} gap_windows={c.gap_windows} "
          f"max_score_diff={c.max_score_diff}")
    print("S", s_line)

    if c.mismatches or c.seq_errors or c.max_score_diff > 3:
        errors.append(f"labels: mismatches {sorted(c.mismatches)[:5]} seq_errors {c.seq_errors}")
    # session 1: windows 0..110 (seq 99..1199); session 2: windows 0..50 (seq 99..599)
    if c.windows + c.gap_windows < 111 + 51 - s["skip"]:
        errors.append(f"too few windows: {c.windows + c.gap_windows} (skip {s['skip']})")
    if s["rx"] != sent or s["proc"] + s["drop"] + s["lvl"] != s["rx"]:
        errors.append(f"accounting: sent {sent} rx {s['rx']} proc {s['proc']} drop {s['drop']} lvl {s['lvl']}")
    if s["rx_bad"] < 1:
        errors.append("the broken frame was not counted as rx_bad")
    if s["rst"] != 1 or s["old"] != 0:
        errors.append(f"second session: rst={s['rst']} old={s['old']} (want 1, 0)")
    # rx == sent is required above, so a hole that is not a ring drop is still an error.
    # lost below drop is a drop with no later frame of this stream (the host stopped, or
    # the next frame restarted the stream) and is not one.
    if s["lost"] > s["drop"]:
        errors.append(f"lost {s['lost']} > drop {s['drop']}: holes other than ring drops")
    for e in errors:
        print("FAIL", e)
    print("qemu stream check", "FAILED" if errors else "OK", f"({LOG})")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
