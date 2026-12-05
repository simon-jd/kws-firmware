"""Board test harness core: one console API over the FRDM-MCXN947 (serial) or a QEMU build (self-test).

A Target boots an image and yields a Console. Every console line is kept bare (in `lines`) and written
to the test's log with the UTC time it arrived, `HH:MM:SS.mmm`, in front of the device text. Notes are
`# HH:MM:SS.mmm <text>`. The log file is docs/results/<milestone>/<stamp>-<test>.log on the board and
build/board-selftest/... on QEMU (stamp = session start, UTC, YYYY-MM-DDTHHMMSSZ, with -2, -3 when the
name is taken).
"""
from __future__ import annotations

import glob
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_HOST = str(ROOT / "host")
if _HOST not in sys.path:
    sys.path.insert(0, _HOST)

from kwshost.constants import STRIDE_FRAMES  # noqa: E402
from kwshost.results import MalformedLine, parse_line  # noqa: E402

PTY_RE = re.compile(r"char device redirected to (/dev/pts/\d+) \(label hostS0\)")
# QEMU's pty backend reads the host side only once it has seen the slave open, and it looks once a second. The
# harness opens the slave at boot and writes nothing before this long after (QemuTarget.wait_stream_connected).
QEMU_PTY_WAIT_S = 1.5
NXP_VID = "1fc9"


def record(line: str, typ: str, note=None) -> dict | None:
    """Field dict of a valid `typ` record, or None.

    A different line, a '#' note and an ignored line are None. A malformed line
    of `typ` is None too: with `note`, it is written to the console log instead
    of being accepted as a half-parsed record. The post-run parse still counts it.
    """
    try:
        parsed = parse_line(line)
    except MalformedLine as err:
        if err.typ == typ and note is not None:
            note(f"malformed KWS {typ}: {line}")
        return None
    if parsed is None or parsed[0] != typ:
        return None
    return parsed[1]


FRAME_S = 0.010  # one 160-sample frame at 16 kHz
WRITE_TIMEOUT_S = 5  # a serial write the device side does not take fails after this, instead of hanging the session
FLASH_LOG = ROOT / "build" / "logs" / "flash.log"  # scripts/flash.sh's log, overwritten by its next call


def flash_log_notes(text: str) -> list[str]:
    """What a flash.sh log says about its programmer calls: how many ('+ ' lines), each 'flash init timed out'
    (pyocd's error and flash.sh's retry marker) and each fatal error. The board log keeps these."""
    lines = text.splitlines()
    calls = sum(1 for line in lines if line.startswith("+ "))
    keep = [line.strip()[:300] for line in lines if "flash init timed out" in line or "FATAL ERROR" in line]
    return [f"{calls} programmer call{'' if calls == 1 else 's'}", *keep]


def timer_uptime_s(seq: int) -> float:
    """How long the timer path has run when it produced frame `seq` (one frame per 10 ms from 0, never reset)."""
    return (seq + 1) * FRAME_S


# A power cycle restarts the probe and the target together: the probe's VCOM enumerates on the host within a few
# seconds of the image starting. Allow that, plus the board clock's drift against the host over the uptime.
COLD_START_SLACK_S = 5.0
COLD_START_DRIFT = 0.001  # 1000 ppm


def udev_initialized(props: str, mono_now: float, wall_now: datetime) -> datetime | None:
    """When udev first set a device up, from `udevadm info --query=property` output (USEC_INITIALIZED, microseconds
    of CLOCK_MONOTONIC; kept across later udev events for the same device). None when the property is missing."""
    m = re.search(r"^USEC_INITIALIZED=(\d+)$", props, re.M)
    if m is None or int(m.group(1)) == 0:
        return None
    return wall_now - timedelta(seconds=mono_now - int(m.group(1)) / 1e6)


def enumerated_at(dev: str, udevadm: str = "udevadm") -> tuple[datetime | None, str]:
    """When the device node `dev` (the MCU-Link VCOM) appeared on the host, per udev, and its probe serial ('' when
    unknown). Unplugging the board's USB cable re-enumerates the probe; a reset through the probe does not."""
    try:
        r = subprocess.run([udevadm, "info", "--query=property", f"--name={dev}"], capture_output=True, text=True,
                           timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    serial_m = re.search(r"^ID_SERIAL_SHORT=(\S+)$", r.stdout, re.M)
    return (udev_initialized(r.stdout, time.monotonic(), datetime.now(timezone.utc)),
            serial_m.group(1) if serial_m else "")


def cold_start_error(started: datetime, enumerated: datetime | None, uptime_s: float) -> str | None:
    """None when the image started together with the probe's last USB enumeration (a power cycle); else why not."""
    if enumerated is None:
        return "cannot tell when the probe's VCOM enumerated (udevadm info has no USEC_INITIALIZED)"
    gap = (started - enumerated).total_seconds()
    tol = COLD_START_SLACK_S + COLD_START_DRIFT * uptime_s
    if abs(gap) <= tol:
        return None
    when = f"{enumerated:%Y-%m-%dT%H:%M:%SZ}"
    if gap > 0:
        return (f"the image started {gap:.0f} s after the probe enumerated ({when}; tolerance {tol:.0f} s): "
                "it was reset, not power-cycled (the probe keeps its USB link through a reset)")
    return (f"the image has run since {-gap:.0f} s before the probe enumerated ({when}; tolerance {tol:.0f} s): "
            "the board kept power while the probe re-enumerated")


def lsusb_nxp() -> str:
    """`lsusb -d 1fc9:` output ('' when no NXP device is attached or lsusb is missing)."""
    try:
        return subprocess.run(["lsusb", "-d", f"{NXP_VID}:"], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def find_port(pattern: str, by_id: str | os.PathLike = "/dev/serial/by-id") -> str | None:
    """First entry under `by_id` matching a glob (the CDC ACM stream). Resolved path, or None.

    `by_id` defaults to /dev/serial/by-id. The MCU-Link console is find_vcom(), not this glob.
    """
    hits = sorted(glob.glob(str(Path(by_id) / pattern)))
    return os.path.realpath(hits[0]) if hits else None


def find_vcom(by_id: str | os.PathLike = "/dev/serial/by-id") -> str | None:
    """Resolved MCU-Link VCOM in `by_id` (default /dev/serial/by-id), or None.

    scripts/lib/vcom.sh is the only match: "mcu-link" in any letter case, then a USB
    interface suffix (-if followed by digits). --port auto, smp.sh and board-detect.sh
    therefore accept the same names.
    """
    helper = ROOT / "scripts" / "lib" / "vcom.sh"
    r = subprocess.run(
        ["bash", "-c", 'set -uo pipefail; . "$1"; kws_vcom_port "$2"', "kws_vcom_port", str(helper), str(by_id)],
        capture_output=True, text=True, timeout=10, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"kws_vcom_port: {r.stderr.strip()}")
    line = r.stdout.strip()
    return os.path.realpath(line) if line else None


def session_stamp(now: datetime | None = None) -> str:
    """UTC session start, `YYYY-MM-DDTHHMMSSZ` (no colons).

    A naive `now` is read as UTC. An aware value is converted to UTC. None is the current UTC time.
    Taken once, when the pytest session builds its context.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    else:
        now = now.astimezone(timezone.utc)
    return now.strftime("%Y-%m-%dT%H%M%SZ")


def log_file(results: str | Path, milestone: str, test_name: str, stamp: str) -> Path:
    """`<results>/<milestone>/<stamp>-<test_name>.log`.

    When that file already exists, the first free `<stamp>-<test_name>-N.log` (N = 2, 3, ...).
    The existing file is not opened. One test computes this once and every Console appends to it.
    """
    directory = Path(results) / milestone
    path = directory / f"{stamp}-{test_name}.log"
    n = 2
    while path.exists():
        path = directory / f"{stamp}-{test_name}-{n}.log"
        n += 1
    return path


def default_results_dir(qemu: bool) -> str:
    """`docs/results` on the board, `build/board-selftest` for the QEMU self-test."""
    return "build/board-selftest" if qemu else "docs/results"


def milestone_name(module_name: str) -> str:
    """Milestone directory for a test module: `test_m2_realtime` -> `m2`, else `misc`."""
    mod = module_name.split(".")[-1]  # test_m0_boot -> m0
    return mod.split("_")[1] if mod.startswith("test_m") else "misc"


def format_host_time(host_time: float) -> str:
    """UTC `HH:MM:SS.mmm` for a host epoch time. Milliseconds are truncated, not rounded."""
    dt = datetime.fromtimestamp(host_time, timezone.utc)
    return f"{dt.strftime('%H:%M:%S')}.{dt.microsecond // 1000:03d}"


# The first line of a boot: MCUboot prints `*** Using Zephyr OS build` and `*** Booting MCUboot`, an image without
# MCUboot (the VCOM stream image) `*** Booting Zephyr OS build`. The application behind MCUboot prints
# `*** Booting Zephyr OS build` too, when MCUboot jumps to it (about 0.4 s later), so one MCUboot boot has two of
# these lines; only the first after a reset starts the boot. A reset can cut a line, so the text may follow other
# output on the same line.
BOOT_START = ("*** Using Zephyr OS build", "*** Booting MCUboot", "*** Booting Zephyr OS build")
# After flash.sh, how long boot() waits for a boot still printing its banner (a boot-start line, no KWS V line yet)
# before it resets the target.
SETTLE_S = 5.0
# After flash.sh, when no boot queued so far is still printing its banner, how long boot() keeps listening for the
# runner's boot to start before it resets the target. On the board the runner's boot has printed its first lines
# by the time flash.sh returns (the `during flash:` notes of every M2 flash); this covers a reset that lands later.
LATE_BOOT_S = 1.0


def boot_start(line: str) -> bool:
    """True when `line` contains the first line of a boot (BOOT_START)."""
    return any(m in line for m in BOOT_START)


def _queued_line(item) -> tuple[float, str]:
    """`(host time, device line)` as the reader queued it.

    A bare string was queued by a host test: stamp it when it is read. The device
    text is unchanged either way.
    """
    if (
        isinstance(item, tuple)
        and len(item) == 2
        and isinstance(item[1], str)
        and isinstance(item[0], (int, float))
        and not isinstance(item[0], bool)
    ):
        return float(item[0]), item[1]
    return time.time(), item


class Console:
    """Lines from a target, with helpers.

    `source` is a queue filled by a reader thread with `(host_time, line)`, the host
    time taken when the line arrived. Host tests queue a bare string; that string is
    stamped when it is read. `lines` is the device text. `times` is the host epoch
    time of each line, in the same order. The log line is `HH:MM:SS.mmm <device line>`
    (UTC). A note is `# HH:MM:SS.mmm <text>`.

    `shell` is False for an image without the Zephyr shell (the VCOM stream image reads the console UART as the
    stream): command() then refuses, so no command bytes reach its stream decoder.

    After skip_to_boot(), lines from an earlier boot are notes: the first readable line is a boot-start line.
    """

    def __init__(self, source: "queue.Queue[str | tuple[float, str]]", write, log_path: Path, shell: bool = True):
        self.q = source
        self._back: list[str] = []
        self._write = write
        self.shell = shell
        self.lines: list[str] = []
        self.times: list[float] = []
        self.requests: list[tuple[float, str]] = []  # (host time, command) of every command() sent
        self._gate: float | None = None  # skip_to_boot(): host time of the reset
        self._gate_label = ""
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path = log_path
        self.log = open(log_path, "a", buffering=1)

    def close(self) -> None:
        self.log.close()

    def note(self, text: str) -> None:
        """A harness annotation in the log (prefixed '#', ignored by the parsers).

        Board logs are committed: paths inside the repository are written relative to it. The time is the host's
        UTC clock, `HH:MM:SS.mmm`, like the device lines'.
        """
        text = text.replace(f"{ROOT}{os.sep}", "")
        self.log.write(f"# {format_host_time(time.time())} {text}\n")

    def drain_as_notes(self, label: str) -> None:
        """Log lines already queued as notes. Do not wait, and do not leave them readable."""
        while True:
            try:
                item = self.q.get_nowait()
            except queue.Empty:
                return
            _arrived, line = _queued_line(item)
            self.note(f"{label}: {line}")

    def settle_as_notes(self, label: str, wait: float = SETTLE_S, late: float | None = None) -> None:
        """Log lines as notes, like drain_as_notes, until no boot is printing its banner and `late` seconds (default
        LATE_BOOT_S) have passed since the call; there is no rolling quiet period after that. A boot is printing its
        banner from a boot-start line until its KWS V line; such a boot is waited for at most `wait` seconds from its
        start. A boot that starts within `late` seconds (the runner's boot when its reset lands after flash.sh
        returns) is waited for the same way. A reset after this does not catch a boot half way through its
        banner."""
        late = LATE_BOOT_S if late is None else late
        open_boot = False
        quiet_end = time.monotonic() + late  # no boot open: listen for a late boot-start until then
        end = quiet_end
        while True:
            try:
                item = self.q.get(timeout=max(0.01, end - time.monotonic()))
            except queue.Empty:
                if time.monotonic() < end:
                    continue
                if open_boot:
                    self.note(f"{label}: no KWS V line within {wait:g} s of that boot's start")
                return
            _arrived, line = _queued_line(item)
            self.note(f"{label}: {line}")
            if boot_start(line):
                if not open_boot:
                    end = time.monotonic() + wait
                open_boot = True
            elif "KWS V " in line and open_boot:
                open_boot = False
                end = quiet_end

    def skip_to_boot(self, since: float, label: str) -> None:
        """From now on, until a boot-start line that arrived at or after `since` (host time, e.g. just before a
        reset), log every line as a note `<label>: <line>` and do not return it. That boot-start line is the first
        line readline() returns; lines and times start there."""
        self._gate, self._gate_label = since, label

    def unread(self, line: str) -> None:
        """Give a line back: the next readline returns it again (not logged twice)."""
        self._back.append(line)

    def readline(self, timeout: float) -> str | None:
        if self._back:
            return self._back.pop()
        end = time.monotonic() + timeout
        while True:
            try:
                item = self.q.get(timeout=max(0.01, end - time.monotonic()))
            except queue.Empty:
                return None
            host_time, line = _queued_line(item)
            if self._gate is None:
                break
            if host_time >= self._gate and boot_start(line):
                self._gate = None
                break
            self.note(f"{self._gate_label}: {line}")
            if time.monotonic() >= end:
                return None
        self.lines.append(line)
        self.times.append(host_time)
        self.log.write(f"{format_host_time(host_time)} {line}\n")
        return line

    def read_until(self, pred, timeout: float) -> list[str]:
        got: list[str] = []
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            line = self.readline(end - time.monotonic())
            if line is None:
                continue
            got.append(line)
            if pred(line):
                return got
        raise TimeoutError(f"no matching line within {timeout:.0f}s (last: {got[-3:]})")

    def collect(self, seconds: float) -> list[str]:
        """Every line for the next `seconds`."""
        got: list[str] = []
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            line = self.readline(end - time.monotonic())
            if line is not None:
                got.append(line)
        return got

    def command(self, cmd: str) -> None:
        if not self.shell:
            raise RuntimeError(f"no shell on this image (its console UART carries the stream): {cmd!r} not sent")
        self.requests.append((time.time(), cmd))
        self.note(f"> {cmd}")
        self._write(f"{cmd}\r".encode())

    def banner(self, timeout: float = 30.0) -> dict:
        line = self.read_until(lambda l: record(l, "V", self.note) is not None, timeout)[-1]
        return record(line, "V")

    def stream_ready(self, timeout: float = 60.0) -> None:
        """Block until the firmware has enabled stream RX (`KWS I stream=ready`).

        The stream image prints that line once, after `uart_irq_rx_enable`. The host
        must not write a frame before this returns. Raises TimeoutError otherwise.
        """
        try:
            self.read_until(lambda line: "KWS I stream=ready" in line, timeout)
        except TimeoutError as exc:
            raise TimeoutError(
                f"no 'KWS I stream=ready' within {timeout}s; stream RX was not enabled ({exc})"
            ) from exc

    def selftest(self, timeout: float = 60.0, poll: float = 5.0) -> dict:
        """The decided self-test verdict (KWS U line, st=pass|fail) of the running image.

        Waits for the spontaneous line and asks again (`kws selftest`) every `poll` seconds, so a verdict
        printed before the console was attached is not missed."""
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"no decided KWS U line within {timeout:.0f}s")
            try:
                line = self.read_until(lambda l: record(l, "U", self.note) is not None, min(poll, left))[-1]
            except TimeoutError:
                self.command("kws selftest")
                continue
            u = record(line, "U")
            if u["st"] != "running":
                return u

    def version(self, timeout: float = 60.0, poll: float = 5.0) -> dict:
        """The KWS V line: the boot banner if it still comes, else ask (`kws version`) every `poll` seconds."""
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"no KWS V line within {timeout:.0f}s")
            try:
                return self.banner(min(poll, left))
            except TimeoutError:
                self.command("kws version")

    def stats(self, timeout: float = 30.0) -> dict:
        """Request an S line and return the first S line that follows (requested or periodic)."""
        self.command("kws stats")
        line = self.read_until(lambda l: record(l, "S", self.note) is not None, timeout)[-1]
        return record(line, "S")

    def features(self, timeout: float = 30.0) -> tuple[int, list[int]]:
        self.command("kws features")
        line = self.read_until(lambda l: record(l, "F", self.note) is not None, timeout)[-1]
        rec = record(line, "F")
        return rec["w"], rec["vals"]


KWS_STATS_EVERY = 10  # app/Kconfig KWS_STATS_EVERY default: the firmware prints an S line after every 10th result


def stats_without_shell(con: Console, sender, pcm_for, sent: int, quiet_s: float = 1.0, max_rounds: int = 5,
                        timeout_s: float = 120.0) -> tuple[dict | None, int]:
    """The S line that counts every frame sent, from an image with no shell (no `kws stats`).

    The firmware prints an S line only after every KWS_STATS_EVERY-th result, so the newest one usually misses the
    last frames. Read until the console has been quiet for `quiet_s` (the ring has drained). The newest S line is
    final when its rx is every frame sent (`sent` plus the frames added here) and lvl is 0. Else continue the
    stream with exactly the frames that bring the next S line: up to the end of the next window (the newest R line's
    seq plus one stride) and one stride for each further result that S line waits for. Its last frame is then the
    last one sent, so nothing arrives after it. The lines the console read before count too: R lines after the
    newest S line, or after the boot banner when no S line has come yet. `sender` is the stream's FrameSender (its
    `seq` is the next seq); `pcm_for(seq, n)` gives the samples of n frames from seq. When the R lines cannot place
    the next S line, add one stride. After `max_rounds` additions, return the newest S line as it is: transport loss
    stays visible, since no S line can count frames that never arrived.

    Returns (newest S line or None, frames added). TimeoutError when the console is not quiet within `timeout_s`.
    """
    end = time.monotonic() + timeout_s
    last_s: dict | None = None
    last_r_seq: int | None = None
    r_since_s = 0
    booted = False  # the console has the V line: with no S line yet, R lines count from boot

    def take(line: str, note=None) -> None:
        nonlocal last_s, last_r_seq, r_since_s, booted
        r = record(line, "R")
        if r is not None:
            last_r_seq, r_since_s = r["seq"], r_since_s + 1
            return
        s = record(line, "S", note)
        if s is not None:
            last_s, r_since_s = s, 0
        elif record(line, "V") is not None:
            last_s, last_r_seq, r_since_s, booted = None, None, 0, True

    for line in con.lines:  # what this console read before (the stream itself)
        take(line)
    padded = rounds = 0
    while True:
        quiet_end = time.monotonic() + quiet_s
        while True:  # quiet: a read found nothing after quiet_end (lines already queued are always read)
            now = time.monotonic()
            if now >= end:
                raise TimeoutError(f"console not quiet for {quiet_s:.1f} s within {timeout_s:.0f} s")
            line = con.readline(max(0.0, min(quiet_end, end) - now))
            if line is None:
                if time.monotonic() >= quiet_end:
                    break
                continue
            quiet_end = time.monotonic() + quiet_s
            take(line, con.note)
        if last_s is not None and last_s["rx"] == sent + padded and last_s["lvl"] == 0:
            return last_s, padded
        if rounds >= max_rounds:
            return last_s, padded
        rounds += 1
        n = STRIDE_FRAMES
        if (last_s is not None or booted) and last_r_seq is not None and r_since_s < KWS_STATS_EVERY:
            to_window = (last_r_seq + STRIDE_FRAMES - (sender.seq - 1)) & 0xFFFFFFFF
            if 0 < to_window <= STRIDE_FRAMES:
                n = to_window + (KWS_STATS_EVERY - r_since_s - 1) * STRIDE_FRAMES
        padded += sender.send_pcm(pcm_for(sender.seq, n)).frames


def _pump(read_line, q: "queue.Queue[tuple[float, str]]", stop: threading.Event) -> None:
    """Queue `(host time, line)` when the newline is read, not when a test consumes it."""
    buf = b""
    while not stop.is_set():
        try:
            chunk = read_line()
        except (OSError, ValueError):
            break
        if not chunk:
            continue
        buf += chunk
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            q.put((time.time(), raw.decode(errors="replace").rstrip("\r")))


class QemuTarget:
    """`west build -d <dir> -t run`: console on stdio; uart1 is a host pty (stream_port)."""

    kind = "qemu"

    def __init__(self, build_dir: Path):
        self.default_dir = self.build_dir = Path(build_dir)
        self.proc: subprocess.Popen | None = None
        self.stream_port: str | None = None
        self._stop = threading.Event()
        self._pty_hold: int | None = None  # our fd on the stream pty's slave, open from boot to close()
        self._pty_held_at: float | None = None  # time.monotonic() when boot opened it

    def boot(self, log_path: Path, build_dir: Path | None = None, timeout: float = 120.0) -> Console:
        self.close()
        self.build_dir = Path(build_dir) if build_dir is not None else self.default_dir
        if not (self.build_dir / "zephyr/zephyr.elf").exists():
            raise FileNotFoundError(f"{self.build_dir}: not built")
        self._stop = threading.Event()
        q: "queue.Queue[tuple[float, str]]" = queue.Queue()
        self.proc = subprocess.Popen(["west", "build", "-d", str(self.build_dir), "-t", "run"], cwd=ROOT,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        threading.Thread(target=_pump, args=(self.proc.stdout.readline, q, self._stop), daemon=True).start()

        def write(data: bytes) -> None:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()

        con = Console(q, write, log_path)
        con.note(f"qemu {self.build_dir}")
        for line in con.read_until(lambda l: PTY_RE.search(l) is not None or "KWS V " in l, timeout):
            m = PTY_RE.search(line)
            if m:
                self.stream_port = m.group(1)
                self._hold_stream_pty()
            elif "KWS V " in line:
                con.unread(line)
        return con

    def _hold_stream_pty(self) -> None:
        """Open the stream pty's slave now and keep it open until close().

        QEMU's pty backend (`-chardev pty`) reads the host side only after it has seen the slave open, and it
        looks once a second. Frames written before that wait in the tty and then reach the guest in one burst at
        emulation speed, far faster than a UART line: the UART ISR reads them in one long run while the stream
        thread waits, and what does not fit in the device's byte buffer counts as rx_ovr. Holding the slave from
        boot, and writing only after wait_stream_connected(), removes that burst. The test's own port is a second
        open of the same slave; closing it leaves this one, so QEMU keeps reading.
        """
        self._pty_hold = os.open(self.stream_port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        self._pty_held_at = time.monotonic()

    def wait_stream_connected(self) -> None:
        """Return once QEMU reads the stream pty: QEMU_PTY_WAIT_S after boot opened it (one QEMU check, margin)."""
        if self._pty_held_at is not None:
            left = self._pty_held_at + QEMU_PTY_WAIT_S - time.monotonic()
            if left > 0:
                time.sleep(left)

    def close(self) -> None:
        self._stop.set()
        if self._pty_hold is not None:
            os.close(self._pty_hold)
            self._pty_hold = self._pty_held_at = None
        pidfile = self.build_dir / "qemu.pid"
        if pidfile.exists() and pidfile.read_text().strip():
            try:
                os.kill(int(pidfile.read_text()), signal.SIGTERM)
            except (ProcessLookupError, ValueError):
                pass
            pidfile.unlink(missing_ok=True)
        if self.proc is not None:
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None


class BoardTarget:
    """FRDM-MCXN947 over the MCU-Link probe: flash (or reset) with scripts/flash.sh, console on `port`."""

    kind = "board"

    def __init__(self, port: str, runner: str, build_dir: Path, baud: int = 115200, flash: bool = True,
                 clip: bool = True, rebuild: bool = True):
        self.rebuild = rebuild
        self.port, self.runner, self.baud, self.do_flash = port, runner, baud, flash
        self.clip_pending = clip  # program the audio partition together with the first image
        self.build_dir = Path(build_dir)
        self.flashed: Path | None = None
        # Console of an image that differs from the default (`baud`, with a shell): build dir -> (baud, shell).
        # The VCOM stream image runs its console at the stream rate and has no shell.
        self.consoles: dict[Path, tuple[int, bool]] = {}
        self.flash_log = FLASH_LOG
        self.flash_notes: list[str] = []  # flash_log_notes() of the last flash
        self.serial = None
        self.stream_port: str | None = None
        self._stop = threading.Event()
        self._reader: threading.Thread | None = None

    def flash(self, build_dir: Path, clip: bool = False) -> None:
        args = ["bash", "scripts/flash.sh", "-r", self.runner]
        if not self.rebuild:
            args.append("--no-rebuild")
        if clip:
            args.append("--clip")
        args.append(str(build_dir))
        self.flash_notes = []
        r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=600)
        try:
            self.flash_notes = flash_log_notes(Path(self.flash_log).read_text(errors="replace"))
        except OSError as e:
            self.flash_notes = [f"no flash log: {e}"]
        if r.returncode != 0:
            raise RuntimeError(f"flash failed ({' '.join(args)}):\n{r.stdout[-2000:]}{r.stderr[-2000:]}")
        self.flashed = Path(build_dir)

    def reset(self) -> None:
        r = subprocess.run(["bash", "scripts/flash.sh", "-r", self.runner, "--reset"], cwd=ROOT,
                           capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise RuntimeError(f"reset failed:\n{r.stdout[-1000:]}{r.stderr[-1000:]}")

    def console_of(self, build_dir: Path) -> tuple[int, bool]:
        """(console baud, shell) of the image in build_dir."""
        return self.consoles.get(Path(build_dir), (self.baud, True))

    def attach(self, log_path: Path, baud: int | None = None, shell: bool = True) -> Console:
        """Open the console without resetting the target (e.g. after an SMP-triggered reset).

        `baud` defaults to the target's console rate; `shell` False: the image has no shell."""
        import serial

        self.close()
        self._stop = threading.Event()
        self.serial = serial.Serial(self.port, baud or self.baud, timeout=0.1, write_timeout=WRITE_TIMEOUT_S)
        self.serial.reset_input_buffer()
        q: "queue.Queue[tuple[float, str]]" = queue.Queue()
        self._reader = threading.Thread(target=_pump, args=(self.serial.readline, q, self._stop), daemon=True)
        self._reader.start()
        return Console(q, self.serial.write, log_path, shell=shell)

    def smp(self, *args: str, timeout: float = 600) -> str:
        """scripts/smp.sh <args> on the console port (the console is closed: SMP needs the port)."""
        self.close()
        env = dict(os.environ, KWS_PORT=self.port, KWS_BAUD=str(self.baud))
        cmd = ["bash", "scripts/smp.sh", *args]
        with subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              start_new_session=True, text=True) as proc:
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                # The script can be waiting on the uploader or a state/read/reset command holding the port.
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                raise
            if proc.returncode != 0:
                raise RuntimeError(f"smp {' '.join(args)} failed:\n{stdout[-2000:]}{stderr[-2000:]}")
            return stdout

    def boot(self, log_path: Path, build_dir: Path | None = None, timeout: float = 30.0) -> Console:
        want = Path(build_dir) if build_dir is not None else self.build_dir
        baud, shell = self.console_of(want)
        con = self.attach(log_path, baud=baud, shell=shell)
        if self.do_flash and self.flashed != want:
            con.note(f"flash {want} ({self.runner})")
            try:
                self.flash(want, clip=self.clip_pending)  # the runner resets the target after programming
            finally:
                for line in self.flash_notes:
                    con.note(f"flash.sh: {line}")
            self.clip_pending = False
            # Slot 0 boots between programming steps, and the runner's reset boots the image just
            # programmed; both print into this console. Log those lines as notes (waiting for a boot
            # still printing its banner), then reset.
            con.settle_as_notes("during flash")
        else:
            con.note(f"reset ({self.runner}), image {self.flashed or 'as flashed'}")
        # The boot being reset keeps printing until the reset (a probe subprocess) takes effect, and a
        # reset-only boot attached to a running image. Read from the boot this reset starts.
        con.skip_to_boot(time.time(), "before reset")
        self.reset()
        return con

    def close(self) -> None:
        # Stop the reader and wait for it (readline returns within the 0.1 s port timeout) before closing the port:
        # pyserial's read on a port closed under it fails with a TypeError inside os.read.
        self._stop.set()
        if self._reader is not None:
            self._reader.join(timeout=2.0)
            self._reader = None
        if self.serial is not None:
            self.serial.close()
            self.serial = None
