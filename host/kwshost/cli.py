"""kwshost command line.

  python -m kwshost send --port /dev/ttyACM1 --wav clip.wav [--rate 1.0] [--loops 1]
  python -m kwshost throughput --port /dev/ttyACM1 [--seconds 10]
  python -m kwshost check --log run.log [--stride 10] [--sent N] [--path auto|timer|stream]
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
from .sender import FrameSender


def _read_wav(path: str) -> list:
    with wave.open(path, "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != 16000:
            raise SystemExit(f"{path}: need 16 kHz mono int16")
        data = w.readframes(w.getnframes())
    import array

    a = array.array("h")
    a.frombytes(data)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tolist()


def _open_port(port: str):
    import serial  # pyserial

    return serial.Serial(port, baudrate=1_000_000, timeout=0.1, write_timeout=1.0)


def cmd_send(a) -> int:
    pcm = _read_wav(a.wav) * a.loops
    with _open_port(a.port) as p:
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
    with _open_port(a.port) as p:
        seq, nbytes, t0 = 0, 0, time.monotonic()
        while time.monotonic() - t0 < a.seconds:
            data = frame.encode(frame.Frame(frame.TYPE_AUDIO, seq, 0, pcm_frame))
            p.write(data)
            nbytes += len(data)
            seq += 1
        p.flush()
        dt = time.monotonic() - t0
    rate = nbytes / dt
    need_1x = frame.MAX_WIRE * 100
    print(
        f"throughput frames={seq} bytes_per_s={rate:.0f} need={THROUGHPUT_MIN_B_S} "
        f"need_1x={need_1x} headroom={rate / THROUGHPUT_MIN_B_S:.2f}x"
    )
    return 0 if rate >= THROUGHPUT_MIN_B_S else 1


def _load(path: str) -> results.ResultLog:
    return results.parse_lines(Path(path).read_text(errors="replace").splitlines())


def cmd_check(a) -> int:
    log = _load(a.log)
    ok = True
    w = seqcheck.check_windows(log.r, a.stride)
    print(
        f"windows={w.windows} skipped={w.skipped} gap_windows={w.gap_windows} "
        f"misaligned={w.misaligned} restarts={w.restarts}"
    )
    ok &= w.misaligned == 0
    if log.s:
        s = log.s[-1]
        # auto: stream builds print clip=none; timer builds print an 8-digit clip CRC.
        # A log with no V line keeps the timer rules.
        if a.path == "auto":
            if not log.v:
                path, path_note = "timer", "path=timer (no V line)"
            elif log.v[-1].get("clip") == "none":
                path, path_note = "stream", "path=stream"
            else:
                path, path_note = "timer", "path=timer"
        else:
            path, path_note = a.path, f"path={a.path}"
        errs = seqcheck.check_accounting(s, path=path, sent=a.sent)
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
    print("CHECK OK" if ok else "CHECK FAILED")
    return 0 if ok else 1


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
    p.add_argument("--wav", required=True)
    p.add_argument("--rate", type=float, default=1.0, help="1.0 = real time (one frame per 10 ms)")
    p.add_argument("--loops", type=int, default=1)
    p.set_defaults(fn=cmd_send)
    p = sub.add_parser("throughput")
    p.add_argument("--port", required=True)
    p.add_argument("--seconds", type=float, default=10.0)
    p.set_defaults(fn=cmd_throughput)
    p = sub.add_parser("check")
    p.add_argument("--log", required=True)
    p.add_argument("--stride", type=int, default=10)
    p.add_argument("--sent", type=int)
    p.add_argument(
        "--path",
        choices=("auto", "timer", "stream"),
        default="auto",
        help="accounting rules: auto is stream when the last V line has clip=none, "
        "timer when it has a clip CRC, and timer when the log has no V line",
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
