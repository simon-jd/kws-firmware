"""kwshost command line.

  python -m kwshost send --port /dev/ttyACM1 --wav clip.wav [--rate 1.0] [--loops 1] [--baud N]
  python -m kwshost send --port /dev/ttyACM1 --clip clip.bin [--rate 1.0] [--loops 1] [--baud N]
  python -m kwshost throughput --port /dev/ttyACM1 [--seconds 10] [--baud N]
  python -m kwshost check --log run.log [--stride 10] [--sent N] [--path auto|timer|stream]
      exit 0 CHECK OK, 1 CHECK FAILED, 3 CHECK INCOMPLETE (path unknown: only the rules of both paths ran)
  python -m kwshost report --log run.log [--title ...]   (markdown on stdout)
  python -m kwshost gen-vectors [--out tests/vectors]
"""

from __future__ import annotations

import argparse
import sys
import time
import wave
from pathlib import Path

from . import frame, results, seqcheck
from .constants import FRAMES_PER_S, SAMPLE_RATE, STRIDE_FRAMES
from .sender import FrameSender


def _read_wav(path: str) -> list:
    with wave.open(path, "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != SAMPLE_RATE:
            raise SystemExit(f"{path}: need 16 kHz mono int16")
        data = w.readframes(w.getnframes())
    import array

    a = array.array("h")
    a.frombytes(data)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tolist()


def _read_clip(path: str) -> list:
    """Raw int16 little-endian PCM (16 kHz mono), the layout of app/audio/clip.bin."""
    data = Path(path).read_bytes()
    if len(data) % 2:
        print(f"{path}: odd byte count", file=sys.stderr)
        raise SystemExit(2)
    import array

    a = array.array("h")
    a.frombytes(data)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tolist()


# CDC ACM ignores the line coding; the MCU-Link VCOM bridge follows it, and the VCOM stream
# image runs at 921600 Bd.
DEFAULT_BAUD = 1_000_000


def _open_port(port: str, baud: int):
    import serial  # pyserial

    return serial.Serial(port, baudrate=baud, timeout=0.1, write_timeout=1.0)


def cmd_send(a) -> int:
    pcm = (_read_wav(a.wav) if a.wav else _read_clip(a.clip)) * a.loops
    with _open_port(a.port, a.baud) as p:
        st = FrameSender(p, period_s=0.010 / a.rate).send_pcm(pcm)
    print(
        f"sent frames={st.frames} bytes={st.bytes} duration_s={st.duration_s:.3f} "
        f"bytes_per_s={st.bytes_per_s:.0f} late_max_ms={st.late_max_s * 1e3:.2f}"
    )
    return 0


# Binding host-to-board rate: twice the 32,000 B/s of 16 kHz 16-bit mono PCM (design section 5).
THROUGHPUT_MIN_B_S = 64_000


def cmd_throughput(a) -> int:
    """Unpaced blast: what the transport sustains, host side. Device-side rx comes from its S line."""
    pcm_frame = [0] * frame.SAMPLES
    with _open_port(a.port, a.baud) as p:
        seq, nbytes, t0 = 0, 0, time.monotonic()
        while time.monotonic() - t0 < a.seconds:
            data = frame.encode(frame.Frame(frame.TYPE_AUDIO, seq, 0, pcm_frame))
            p.write(data)
            nbytes += len(data)
            seq += 1
        p.flush()
        dt = time.monotonic() - t0
    rate = nbytes / dt
    need_1x = frame.MAX_WIRE * FRAMES_PER_S
    print(
        f"throughput frames={seq} bytes_per_s={rate:.0f} need={THROUGHPUT_MIN_B_S} "
        f"need_1x={need_1x} headroom={rate / THROUGHPUT_MIN_B_S:.2f}x"
    )
    return 0 if rate >= THROUGHPUT_MIN_B_S else 1


def _load(path: str) -> results.ResultLog:
    return results.parse_lines(Path(path).read_text(errors="replace").splitlines())


# `check` exit codes: 0 every rule passed, 1 a rule failed (or a KWS E line, or no S line),
# CHECK_INCOMPLETE_RC nothing failed but the input path was unknown, so the timer and stream
# rules did not run. Not 2: argparse exits with 2 on a usage error.
CHECK_INCOMPLETE_RC = 3


def cmd_check(a) -> int:
    log = _load(a.log)
    ok = True
    path = None
    w = seqcheck.check_windows(log.r, a.stride)
    print(
        f"windows={w.windows} skipped={w.skipped} gap_windows={w.gap_windows} "
        f"misaligned={w.misaligned} restarts={w.restarts}"
    )
    ok &= w.misaligned == 0
    if log.s:
        s = log.s[-1]
        # auto: stream builds print clip=none; timer builds print an 8-digit clip CRC.
        # With no V line (a capture started mid-run), or a V line from before clip= existed,
        # the path is unknown and only the rules of both paths apply.
        if a.path == "auto":
            unknown = "only the rules of both paths; pass --path timer|stream for the rest"
            if not log.v:
                path, path_note = "unknown", f"path=unknown (no V line: {unknown})"
            elif "clip" not in log.v[-1]:
                path, path_note = "unknown", f"path=unknown (V line has no clip=: {unknown})"
            elif log.v[-1]["clip"] == "none":
                path, path_note = "stream", "path=stream"
            else:
                path, path_note = "timer", "path=timer"
        else:
            path, path_note = a.path, f"path={a.path}"
        # strict=False: logs of older images have no lvl= on their S lines.
        errs = seqcheck.check_log(log.s, path, sent=a.sent, strict=False)
        tl = f" transport_loss={a.sent - s['rx']}" if a.sent is not None else ""
        print(
            f"last S: rx={s['rx']} proc={s['proc']} drop={s['drop']} lvl={s.get('lvl')} "
            f"lost={s['lost']}{tl} {path_note}"
        )
        for e in errs:
            print(f"ACCOUNTING ERROR: {e}")
        ok &= not errs
    else:
        print("no KWS S line in log")
        ok = False
    # KWS E lines are device-side failures. Print each one and fail the check.
    for text in log.e:
        print(f"DEVICE ERROR: {text}")
        ok = False
    print(f"malformed={log.malformed}")
    if not ok:
        print("CHECK FAILED")
        return 1
    if path == "unknown":
        print("CHECK INCOMPLETE: input path unknown, timer and stream rules not checked (pass --path timer|stream)")
        return CHECK_INCOMPLETE_RC
    print("CHECK OK")
    return 0


def cmd_report(a) -> int:
    log = _load(a.log)
    st = results.latency_stats(log.r)
    v = log.v[-1] if log.v else {}
    s = log.s[-1] if log.s else {}

    def ms(x):
        return "-" if x is None else f"{x / 1000:.2f}"

    print(f"### {a.title}\n")
    if v:
        print(f"Firmware `{v['fw']}` git `{v['git']}` model `{v['model']}` clock {v['clk'] / 1e6:.0f} MHz\n")
    print("| windows | latency P50 (ms) | P99 (ms) | max (ms) | inference P50 (ms) | max (ms) | miss ratio | gap windows |")
    print("|---|---|---|---|---|---|---|---|")
    print(
        f"| {st['n']} | {ms(st['lat_p50_us'])} | {ms(st['lat_p99_us'])} | {ms(st['lat_max_us'])} | "
        f"{ms(st['inf_p50_us'])} | {ms(st['inf_max_us'])} | {st['miss_ratio']:.4f} | {st['gap_windows']} |"
    )
    if s:
        # This line's fields, in the order it printed them (later counters are appended on the device).
        keys = list(s)
        print("\n| " + " | ".join(keys) + " |")
        print("|" + "---|" * len(keys))
        print("| " + " | ".join(str(s[k]) for k in keys) + " |")
    if log.e:
        print(f"\ndevice errors: {len(log.e)}")
        print("```")
        for text in log.e:
            print(text)
        print("```")
    return 0


def cmd_gen_vectors(a) -> int:
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, mk in sorted(frame.GOLDEN.items()):
        data = frame.encode(mk())
        (out / f"wire_{name}.bin").write_bytes(data)
        print(f"wire_{name}.bin {len(data)} B")
    for name, (block, _cls) in sorted(frame.REJECTS.items()):
        data = block + b"\x00"
        (out / f"wire_reject_{name}.bin").write_bytes(data)
        print(f"wire_reject_{name}.bin {len(data)} B")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="kwshost")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("send")
    p.add_argument("--port", required=True)
    p.add_argument(
        "--baud",
        type=int,
        default=DEFAULT_BAUD,
        help="line coding (default %(default)s; VCOM stream image is 921600)",
    )
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--wav", help="16 kHz mono int16 WAV")
    source.add_argument("--clip", help="raw int16 little-endian PCM, 16 kHz mono")
    p.add_argument("--rate", type=float, default=1.0, help="1.0 = real time (one frame per 10 ms)")
    p.add_argument("--loops", type=int, default=1)
    p.set_defaults(fn=cmd_send)
    p = sub.add_parser("throughput")
    p.add_argument("--port", required=True)
    p.add_argument(
        "--baud",
        type=int,
        default=DEFAULT_BAUD,
        help="line coding (default %(default)s; VCOM stream image is 921600)",
    )
    p.add_argument("--seconds", type=float, default=10.0)
    p.set_defaults(fn=cmd_throughput)
    p = sub.add_parser("check")
    p.add_argument("--log", required=True)
    p.add_argument("--stride", type=int, default=STRIDE_FRAMES)
    p.add_argument("--sent", type=int)
    p.add_argument(
        "--path",
        choices=("auto", "timer", "stream"),
        default="auto",
        help="accounting rules: auto is stream when the last V line has clip=none, "
        "timer when it has a clip CRC, and only the rules of both paths when the log "
        "has no V line or its V line has no clip= (then a log with no error ends with "
        "CHECK INCOMPLETE, exit 3)",
    )
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("report")
    p.add_argument("--log", required=True)
    p.add_argument("--title", default="Run")
    p.set_defaults(fn=cmd_report)
    p = sub.add_parser("gen-vectors")
    p.add_argument("--out", default=str(Path(__file__).resolve().parents[2] / "tests" / "vectors"))
    p.set_defaults(fn=cmd_gen_vectors)
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
