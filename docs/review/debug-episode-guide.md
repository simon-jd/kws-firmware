# Debugging episode guide: a frame-sequence gap under overload

This guide prepares one hands-on debugging episode on the FRDM-MCXN947: overload the pipeline until the frame
sequence jumps, use the debugger, the timestamps and the buffer state to find out whether the missing frames are lost
in **receive**, in the **queue** or at **inference**, fix it, and rerun the same audio to compare the accounting. It
lists the commands and the instruments this repository has and how to read them. It does not say where the gap comes
from: finding that is the exercise.

Conventions:

- Run from the repository root after `. scripts/env.sh`. Host tools run from `host/` (`python -m kwshost ...`, the
  repository's `.venv`). The debugger is `$ZEPHYR_SDK_INSTALL_DIR/gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gdb`
  (written `arm-zephyr-eabi-gdb` below).
- **(board)** marks a command that needs the board and its MCU-Link probe. These follow `scripts/flash.sh`,
  `scripts/board-test.sh` and the Zephyr `west` runners for this board (`pyocd`, `linkserver`, `jlink`). Each
  section says which of them were run on an FRDM-MCXN947 for this guide and what happened, with the board logs in
  `docs/results/debug-guide/` (its README lists them; like the results in section 6, read the logs after the
  episode). USB1 carries CDC frame data and the MCU-Link VCOM carries the console.
  Run `getfacl -e` on the tty that the USB1 by-id link resolves to and check the named user's effective read/write
  permissions before sending. pyOCD is in the repository's `.venv`. NXP LinkServer is a separate install.
- **(QEMU)** marks a command exercised on the QEMU build (`mps2/an521/cpu0`, `qemu-m33` and `qemu-m33-stream`).
  Use the board for timing measurements. Unmarked commands run on the
  build host alone (building, the host checks on a saved log).
- Symbol names and debugger expressions were checked against the `frdm` and `frdm-stream` ELFs
  (`arm-zephyr-eabi-nm`, and `arm-zephyr-eabi-gdb` without a target); section 4.6 says which debugger steps were
  also tried on QEMU's gdbstub with a live target. `host/tests/test_debug_guide.py` checks that the names this guide
  uses (the symbol and field tables, the gdb commands and their variables, shell commands, console fields, build
  targets, script options, paths and host commands) still exist in the code; its docstring lists what it covers.

## 1. Where a frame can go missing

```
timer path:   tick() (k_timer ISR, every 10 ms) ------------------------------+
stream path:  uart_isr() -> rx_bytes -> stream() -> kws_wire_rx_feed()         |
              -> deliver() -----------------------------------------------------+-> kws_ring (KWS_RING_SLOTS slots)
                                                                                         |
consumer thread kws_infer: handle_frame() -> kws_sched_on_frame() -> kws_sched_decide()   |
                           -> run_window() -> kws_infer_run() -> kws_report_post() -> report_q
report thread kws_report:  print() -> console (KWS R, KWS S, KWS F lines)
```

| Stage | What can be lost | Counted in | Code |
|---|---|---|---|
| receive (stream path) | bytes that do not fit the byte ring | `rx_ovr` (S line) | `uart_isr`, `app/src/producer_stream.c` |
| receive (stream path) | frames with bad COBS, magic, version, length or CRC | `rx_bad` (S line) = `wire.crc + wire.proto + wire.size + wire.cobs + wire.overrun` | `kws_wire_rx_feed`, `lib/kwscore/src/frame_wire.c` |
| receive (stream path) | frames sent but not yet accounted for at the ring | `sent - rx` (`transport_loss` in `kwshost check --sent`); take the final snapshot in section 3.3 | host side |
| queue | a frame that arrives while the ring is full (the incoming frame is dropped) | `drop`, `dfirst`, `dlast`; see also `hwm`, `lvl` | `kws_ring_produce_drop`, `lib/kwscore/src/ring.c` |
| consumer | a forward jump in seq: every missing seq is counted, at most one window (100 frames) of the hole is filled with silence | `lost` (S line), `gap=1` (R line) | `kws_sched_on_frame`, `lib/kwscore/src/sched.c` |
| consumer | an old or duplicate seq; a stream restart | `old`, `rst` | `kws_sched_on_frame` |
| inference | full windows skipped when several close on one frame, or when backlog above `CONFIG_KWS_SKIP_BACKLOG` or an inference in flight prevents the newest one from running | `skip` | `kws_sched_decide` |
| inference | a result more than 100 ms after its window's last frame | `miss` (S line), `miss=1` (R line) | `kws_sched_on_result` |
| report | a result, stats or feature message that found no queue slot within `CONFIG_KWS_REPORT_WAIT_MS` | `rep_lost` | `post`, `app/src/report.c` |

## 2. Images, console and the clip

| Target | Build | Input | Notes |
|---|---|---|---|
| `frdm-mcuboot` | `bash scripts/build.sh frdm-mcuboot` | timer path: the known clip from the `audio` flash partition | the image the board tests flash; ELF `build/app-frdm-mcuboot/app/zephyr/zephyr.elf` |
| `frdm` | `bash scripts/build.sh frdm` | timer path, no bootloader | links at flash offset 0, so it replaces MCUboot until the next board-test flash; ELF `build/app-frdm/zephyr/zephyr.elf` |
| `frdm-stream` | `bash scripts/build.sh frdm-stream` | stream path over USB CDC ACM (the board's high-speed USB1 connector) | console and shell stay on the MCU-Link VCOM |
| `frdm-stream-vcom` | `bash scripts/build.sh frdm-stream-vcom` | stream path on the MCU-Link VCOM at 921600 Bd | the shell is off: no `kws` commands; S lines only every `CONFIG_KWS_STATS_EVERY` runs |
| `qemu-m33`, `qemu-m33-stream` | `bash scripts/build.sh qemu-m33` (and `qemu-m33-stream`) | timer path / stream on QEMU's `uart1` | for rehearsing the commands and the debugger steps |

Flashing (pyOCD by default; pass `-r linkserver` to `scripts/flash.sh` for LinkServer):

```bash
# (board) MCUboot + signed app + the clip, then the milestone 0 checks
bash scripts/board-test.sh m0 -m m0 --build-dir build/app-frdm-mcuboot
# (board) an image without MCUboot, and the clip into the audio partition of that build's layout
bash scripts/flash.sh --clip build/app-frdm
# (board) choose the stream image for the data cable in use
bash scripts/flash.sh build/app-frdm-stream
# (board) VCOM alternative
bash scripts/flash.sh build/app-frdm-stream-vcom
```

On the board: the milestone 0 command is the one behind `docs/results/m0.md`. `flash.sh --clip build/app-frdm`
wrote the clip at 0x194000 and then the image, each in one programmer call, and the image booted with
`slot=-1 img=none` and `clip=9f9772db` in its V line (`docs/results/debug-guide/02-flash.log`, `02-console.log`).
`flash.sh build/app-frdm-stream-vcom` was run in section 4.6 (`11b-steps.log`) and by the harness in section 3.3.
For the December 5 USB1 check, `scripts/flash.sh -r pyocd --no-rebuild build/app-frdm-stream` programmed the
stream image in one call. The [M0 log](../results/m0/2026-12-05T051943Z-cdc-console.log) shows its banner and ready line.

For timer and USB CDC input, the console is the MCU-Link VCOM at 115200 Bd
(`scripts/lib/vcom.sh` finds it). Keep a log of every run. For VCOM input, use section 3.3's
921600 Bd capture on the shared data and console port.

```bash
# (board)
port=$(. scripts/lib/vcom.sh && kws_vcom_port)
screen -L -Logfile run-before.log "$port" 115200
```

On the board, `kws_vcom_port` printed the MCU-Link's `-if02` entry, and the screen log held a boot of the `frdm`
image with its V line and the replies to `kws version` and `kws stats` typed in screen
(`docs/results/debug-guide/04-run-before.log`, `04-steps.log`). The log keeps the carriage returns and the prompt's
colour codes, and `kwshost check` reads it as it is. Start screen before the boot you want to log, for example with
`bash scripts/flash.sh --reset` from another terminal once screen is open: that log began with the end of the
previous boot, which `kwshost check` counted as `restarts=1` (`04-kwshost-check.log`).

The boot banner, and `kws version`, print the V line. Note its `git=` (firmware commit), `slots=` (ring size) and
`clip=`. On the timer path `clip=` is the CRC-32 of the clip in flash and must match the repository's clip; the
stream recipes send that same file:

```bash
# prints 9f9772db for the clip in this repository
python3 -c "import zlib; print(f'{zlib.crc32(open(\"app/audio/clip.bin\", \"rb\").read()):08x}')"
```

## 3. Reproduce the gap with the same audio

### 3.1 Timer path from the board-test harness (start here)

`test_slow_consumer` (`tests/board/test_m2_realtime.py`) boots, waits for window 2, sets `kws inject 50`, `120` or
`250` (an extra sleep after each inference), holds it (30 s on the board, 5 s on QEMU), reads an S line, sets
`kws inject 0` and reads S lines until the backlog has drained (`recovered` in `tests/board/checks.py`).
`test_dropped_seq_range` holds `kws inject 250`, then sends `kws stats`, `kws reset`, `kws stats` and
`kws inject 0`. `test_stats_and_reset_under_overload` does the same with more checks on the replies.

```bash
# (board)
bash scripts/board-test.sh m2 -m m2 --build-dir build/app-frdm-mcuboot -k "test_slow_consumer or test_dropped_seq_range"
# (QEMU)
bash scripts/board-test.sh overload --qemu build/app-qemu-m33 -k "test_slow_consumer or test_dropped_seq_range"
```

The board command ran for this guide with 4 passed (`docs/results/debug-guide/05-board-test-m2.log`).
The console logs go to `docs/results/m2/<stamp>-<test>.log` on the board and to
`build/board-selftest/m2/<stamp>-<test>.log` on QEMU. The harness notes (lines starting with `#`) hold the commands
with their host times, the loaded and recovered S lines, and `recovery_ms` / `host_recovery_s` (both defined in plan
Task 11).

### 3.2 Timer path by hand

Start from a fresh timer boot. Save the first S line and an R line before enabling the extra sleep:

```
kws stats
```

Enable the 250 ms sleep, then wait 10 to 30 seconds. A window closes every 100 ms. Each loaded R line's
`inf_us` already includes the sleep. Compare it with the pre-injection R line in microseconds.

```
kws inject 250
```

Request the loaded S line. Wait for the reply before turning the sleep off:

```
kws stats
kws inject 0
```

Sample again until two consecutive S lines have unchanged `drop` and `miss`, the later `lvl` is at most 10,
and the increase in `rx` exceeds that later `lvl`:

```
kws stats
```

```bash
# (QEMU) the same commands from a script: "<delay in s> <command>" per line
printf '12 kws stats\n1 kws inject 250\n15 kws stats\n1 kws inject 0\n15 kws stats\n' > /tmp/overload.txt
bash scripts/qemu-run.sh 55 build/app-qemu-m33 /tmp/overload.txt     # log: build/logs/qemu-run.log
```

### 3.3 Stream path: the same clip from the host

`kwshost send` paces frames on an absolute schedule (`--rate 1.0` is one frame per 10 ms, `2.0` one per 5 ms) and
numbers them from seq 0. Start each manual send from a fresh boot with its own console log, including the V line.
Wait for `KWS I stream=ready`. For an overload, send faster than real time. Images with a shell can also
set `kws inject <ms>` on the console first and send at 1x. Leave the counters running until the final snapshot.

```bash
# (board) frdm-stream: console on the VCOM, frames on the CDC ACM port
(cd host && python -m kwshost send --port /dev/serial/by-id/*kws-firmware_stream* --clip ../app/audio/clip.bin \
    --rate 2.0 --loops 5)
```

On December 5 this CDC command sent 6,000 frames in 29.995 s. Two `kws stats` replies more than one second apart
showed `rx=proc=6000` and `lvl=0`. The checker with `--sent 6000` reported zero transport loss, ring drops or
misaligned windows. The scheduler skipped 203 windows at this rate. [Sender and check](../results/debug-guide/07c-cdc-host.log) · [VCOM snapshots](../results/debug-guide/07c-cdc-console.log)

**Final snapshot (frdm-stream and QEMU).** Once the sender returns, keep its `sent frames=` count (`N`) and stop
sending. Type `kws stats` on the firmware console and wait for a new `KWS S` line. Request another at least one
second later. Repeat until two replies have `lvl=0` and the same `rx`. Check that the last reply has reached the
saved log before running `kwshost check`. A periodic S line can precede the end of the send even when its ring was
empty. Comparing that old `rx` with `N` would count later arrivals as transport loss.

If the final `rx` is below `N`, record the deficit at that observation time and investigate pending input and
receiver errors. Only enter an exact loss in section 6 if you can account for all arrivals through the end of the
run. Without that evidence, keep the raw counts and omit `--sent` from the comparison.

**Manual VCOM capture and send (`frdm-stream-vcom`).** Use Bash from the repository root in both serial
terminals. Close any other console reader. Start the logger before the target boot you want to
trace. It waits for each complete console line, including across pauses at a breakpoint.
Use a fresh logfile for each boot.

```bash
# (board) manual VCOM log terminal
port=$(. scripts/lib/vcom.sh && kws_vcom_port)
set -o pipefail
python -u - "$port" <<'PY' | tee run-before.log
import sys
import serial

with serial.Serial(sys.argv[1], 921600) as console:
    for line in console:
        sys.stdout.buffer.write(line)
PY
```

Prepare the VCOM image in section 2 before the measured run. With the logger listening and the probe free,
start one fresh boot:

```bash
# (board) before attaching GDB
bash scripts/flash.sh --reset
```

Check this boot's V line and `KWS I stream=ready` in the log. For a debugger run, attach using the VCOM
pair in section 4.6, arm the probes and continue. If GDB is already attached to this logged boot and
the probes are armed, go directly to the sender. With the core running, send from a separate terminal.
Keep the logger and debugger connected throughout.

```bash
# (board) manual VCOM sender terminal
port=$(. scripts/lib/vcom.sh && kws_vcom_port)
(cd host && python -m kwshost send --port "$port" --baud 921600 --clip ../app/audio/clip.bin --rate 2.0)
```

Save the sender's count. At a watchpoint, record the stop and resume to collect subsequent output. End
the logger with Ctrl-C after recording the last periodic S. A second boot banner after arming the probes
means the trace and sender counts need a fresh run.

On the board, this recipe ran with the trace of section 4.6 armed: logger, `flash.sh --reset`, the VCOM server and
GDB pair, the probes, `continue`, the sender. The log has the V line, `KWS I stream=ready`, R and S lines during
the send and further lines after the resume from the watch stop (`docs/results/debug-guide/07-run-before.log`). The
sender printed its `sent frames=` count (`07-send.log`), and the server and GDB kept the probe until the detach
after the send (`07-steps.log`, `07-gdb.log`).

**VCOM accounting.** On `frdm-stream-vcom` you cannot request stats. A manual send has zero extra frames
and can finish between two periodic S lines. In the harness log, the `2x: sent` note gives the initial count
and the extra frames sent at 1x. Add them to get the total. Record all three numbers and the last observed
S line's `rx` and `lvl`.

- If `rx` equals the total and `lvl=0`, the snapshot accounts for the whole send, including the extra frames.
  Enter zero transport loss for that run.
- The harness can also stop after five rounds of extra frames and print “final S line” using an older snapshot.
  An empty ring at that snapshot, a passing test, or `CHECK OK` can all occur while later arrivals are missing
  from the log. If the counts do not reconcile, leave exact transport loss blank and run `kwshost check` without
  `--sent`. A separate receive count covering the end of input is needed to measure the loss in that case.

```bash
# (board) frdm-stream, after confirming the snapshot covers the whole send in run-before.log
read -rp 'Frame count printed by send: ' N
(cd host && python -m kwshost check --log ../run-before.log --sent "$N")
# (board) independent harness runs: release the debugger and close the console logger first
bash scripts/board-test.sh m1 -m m1 -k test_stream_2x
bash scripts/board-test.sh m1 -m m1 --stream-transport vcom -k test_stream_2x
```

The `--stream-transport vcom` run passed on the board, and its log has the `2x: sent` note and the final S line
(`docs/results/debug-guide/07h-board-test-m1.log`, `07h-test_stream_2x.log`). The same 2× test passed in the [five-test CDC run](../results/m1.md#usb1-cdc-stream) with explicit CDC selection and a reset of the flashed image. The host check used `--sent 2000` on that test’s own log.

On QEMU, start the stream image in terminal 1. In terminal 2, use the pty named in
`char device redirected to /dev/pts/<n> (label hostS0)`. Run `. scripts/env.sh` in both terminals.

```bash
# (QEMU) terminal 1: console, logged
bash scripts/build.sh qemu-m33-stream
west build -d build/app-qemu-m33-stream -t run 2>&1 | tee build/logs/stream-run.log
```

QEMU polls for an open stream pty. Hold it open in terminal 2 and wait 1.5 seconds before sending, as the QEMU
harness does. This gives QEMU time to connect before the first paced write.

```bash
# (QEMU) terminal 2, once terminal 1 prints KWS I stream=ready
read -rp 'Stream pty printed by QEMU: ' port
exec {streamfd}<>"$port"
sleep 1.5
(cd host && python -m kwshost send --port "$port" --clip ../app/audio/clip.bin --rate 2.0)
```

Back in terminal 1, type `kws stats` after the sender finishes and repeat it as described under **Final snapshot**
above. In terminal 2, compare the checker's `last S:` counters with that final reply. Use the count below when
the snapshot covers the whole send. If frames may still be arriving, omit `--sent` and its argument.

```bash
# (QEMU) terminal 2
read -rp 'Frame count printed by send: ' N
(cd host && python -m kwshost check --log ../build/logs/stream-run.log --sent "$N")
exec {streamfd}>&-
```

Quit QEMU in terminal 1 with Ctrl-a x before starting the harness. The pty may stall on the first write and
deliver frames in bursts. Record the sender's `late_max_ms` alongside the device's `skip` and `drop`.

```bash
# (QEMU) the harness test that sends garbage and a frame with a bad CRC (rx_bad) between two streams
bash scripts/qemu-stream.sh
```

## 4. Instruments

### 4.1 Console lines

The S line is printed on `kws stats` and after every `CONFIG_KWS_STATS_EVERY` (default 10) runs. The consumer takes
the snapshot with the producer locked out (`irq_lock()` in `post_stats`), so the ring's counters in one S line are
consistent with each other.

| S field | Meaning |
|---|---|
| `rx` | frames offered to the ring (committed + dropped) since boot or `kws reset` |
| `proc` | frames the consumer took out of the ring, including ones it then discarded as old |
| `drop` | frames dropped because the ring was full |
| `lvl` | frames in the ring at the snapshot |
| `lost` | seqs missing from the sequence the consumer saw (all of them; at most one window of each hole is filled with silence) |
| `hwm` | highest ring level right after a commit |
| `run`, `skip`, `miss` | windows run, windows skipped, results past the 100 ms deadline |
| `ram_arena`, `stack_min` | TFLM arena bytes in use; unused bytes of the inference thread's stack |
| `rx_bad` | stream frames rejected by the decoder (since boot; `kws reset` keeps it) |
| `rx_ovr` | stream bytes lost before the decoder (since boot) |
| `old`, `rst` | frames discarded as old or duplicate; stream restarts |
| `rep_lost` | report messages that found no queue slot in time (since boot) |
| `dfirst`, `dlast` | seq of the first and of the newest dropped frame since boot or `kws reset` (0 when `drop` is 0) |
| `t_up`, `t_busy`, `t_fe`, `t_inf`, `t_rep` | microseconds since boot or `kws reset`: wall time, non-idle CPU, front end, `kws_infer_run`, report printing (0 without `CONFIG_KWS_STAGE_TIMING`) |

| R field | Meaning |
|---|---|
| `w`, `seq` | window index; the frame the window ran on (`10 w + 99`, except a window that closed inside a hole) |
| `t_last` | when the producer committed that frame, microseconds since boot (from the frame's `t_rx`) |
| `t_res` | when the result was ready; latency is `t_res - t_last`, and `miss=1` when it is above 100 ms |
| `inf_us` | inference time, including the `kws inject` sleep |
| `gap` | 1 when the window holds silence-filled frames |

The full line formats are in "Interfaces" in `docs/plan.md` and in `app/src/report.c`.

### 4.2 Shell commands

| Command | Effect |
|---|---|
| `kws stats` | queue an S line; served between frames, also while the ring stays full |
| `kws reset` | zero the counters; queued frames stay, and holes at or before the newest dropped seq are not counted again |
| `kws inject <0..10000>` | extra sleep in ms after every inference: the slow-consumer knob |
| `kws features` | dump the next window's INT8 features as a KWS F line |
| `kws version` | print the V line |
| `kws selftest` | print the upgrade self-test line (KWS U), in images with `CONFIG_KWS_SELFTEST` |

### 4.3 Host tools

`python -m kwshost check --log <log> [--sent N] [--path auto|timer|stream]` (`host/kwshost/cli.py`):

- prints `windows= skipped= gap_windows= misaligned= restarts=` from the R lines, then
  `last S: rx= proc= drop= lvl= lost= [transport_loss=] path=`, then any `ACCOUNTING ERROR:` and `DEVICE ERROR:`
  lines and `malformed=`;
- exit 0 `CHECK OK`, 1 `CHECK FAILED`, 3 `CHECK INCOMPLETE` (the log has no V line, or one without `clip=`, so the
  input path is unknown and only the rules of both paths ran; pass `--path`);
- rules (`check_accounting` in `host/kwshost/seqcheck.py`): every S line `rx == proc + drop + lvl`; on the timer path
  `lost <= drop` on every line, and `lost >= drop` on the last line when its `lvl` is 0. For a timer capture still
  in progress, establish the cutoff in section 5 before interpreting that last-line check. With `--sent`, the
  checker tests `rx <= sent` on the last S line and, on the stream path, `lost <= drop + (sent - rx)`.

Each R line describes one reported window. Its `seq` identifies the last frame in that window. Consecutive full
windows normally end 10 frames apart. Use `kwshost check` on these lines. Its `check_windows` uses the first
unflagged window in each segment to align the stride, then counts unreported positions between results.
`gap_windows` counts printed windows flagged with `gap=1`. For missing input frames, read `lost` on the
S lines or trace each frame at one stage. Use
`check_sequence` on a trace that should contain every successive frame in one stream, once per frame. It counts
missing sequence numbers within the observed range, duplicates and reordering, accounting for 32-bit wrap.

`python -m kwshost report --log <log> --title <title>` prints latency P50, P99 and max, inference P50 and max,
miss ratio, gap windows, and the last S line's fields.

```bash
# (QEMU)
cd host && python -m kwshost check --log ../build/logs/qemu-run.log
```

### 4.4 Timestamps in the ring

Each slot (`struct kws_frame` in `lib/kwscore/include/kws/ring.h`) holds `seq`, `t_rx` (the low 32 bits of the cycle
counter when the producer committed it) and `flags` (`KWS_FRAME_F_STREAM`, 1, when the stream path wrote it; 0 from
the timer path). Convert cycles with `clk=` from the V line. The R line's `t_last` is the same stamp, extended to
64 bits and converted to microseconds.

### 4.5 Symbols

Static names are qualified with their file in gdb (`'consumer.c'::sched`); the table gives the file.

| Symbol | Kind | File | Fields and use |
|---|---|---|---|
| `kws_ring` | global `struct kws_ring` | `app/src/consumer.c` | `head`, `tail` (free-running; level = `head - tail`), `rx`, `drop`, `drop_first_seq`, `drop_last_seq`, `hwm`, `tail_base`, `producing`, `consuming`, `slots`, `mask` |
| `slots` | static `struct kws_frame[]` | `app/src/consumer.c` | the ring storage, `CONFIG_KWS_RING_SLOTS` entries |
| `sched` | static `struct kws_sched` | `app/src/consumer.c` | `next_seq`, `last_gap_seq`, `gap_seen`, `inflight`, `inflight_seq`, `drop_mark`, `drop_mark_seq`, `st.lost_seq`, `st.gaps`, `st.win_skip`, `st.win_miss` |
| `inject_ms` | static `atomic_t` | `app/src/consumer.c` | the `kws inject` value |
| `kws_frame_sem` | `struct k_sem` | `app/src/consumer.c` | given once per committed frame and once per `kws stats` or `kws reset` request; the consumer waits on it |
| `seq`, `pos` | static | `app/src/producer_timer.c` | the next seq the timer stamps; its position in the clip |
| `frame_timer` | `struct k_timer` | `app/src/producer_timer.c` | the 10 ms frame timer |
| `rx_bytes` | `struct ring_buf` | `app/src/producer_stream.c` | the byte ring between `uart_isr` and `stream` |
| `rx_ovr` | static `atomic_t` | `app/src/producer_stream.c` | bytes lost because the byte ring was full |
| `wire` | static `struct kws_wire_rx` | `app/src/producer_stream.c` | decoder counters `ok`, `crc`, `proto`, `size`, `cobs`, `overrun` |
| `report_q` | `struct k_msgq`, 32 messages | `app/src/report.c` | `used_msgs` |
| `report_lost` | static `uint32_t` | `app/src/report.c` | printed as `rep_lost` |

| Function | File | Context |
|---|---|---|
| `tick` | `app/src/producer_timer.c` | timer ISR: the timer-path producer |
| `uart_isr` | `app/src/producer_stream.c` | UART ISR: bytes into `rx_bytes` |
| `stream`, `deliver` | `app/src/producer_stream.c` | stream thread: the stream-path producer (`deliver` is inlined) |
| `kws_wire_rx_feed` | `lib/kwscore/src/frame_wire.c` | frame decoder, called by `stream` |
| `kws_ring_produce_begin`, `kws_ring_produce_commit`, `kws_ring_produce_drop` | `lib/kwscore/src/ring.c` | producer side of the ring |
| `kws_ring_consume_peek`, `kws_ring_consume_release` | `lib/kwscore/src/ring.c` | consumer side of the ring |
| `consumer`, `handle_frame`, `run_window`, `post_stats` | `app/src/consumer.c` | inference thread (`handle_frame` and `run_window` are inlined) |
| `kws_sched_on_frame`, `kws_sched_decide`, `kws_sched_on_result` | `lib/kwscore/src/sched.c` | sequence accounting and the run/skip decision |
| `kws_infer_run` | `app/src/infer_tflm.cpp` | one inference |
| `kws_report_post`, `post` | `app/src/report.c` | queueing a message for the report thread |

### 4.6 Debugger

Choose the image that supplies the audio for this run. On QEMU, build that target as in section 2. On the
board, keep the build directory and the original ELF from the flash. The attach and server commands below
skip rebuilding so pending source edits cannot replace that ELF. If the directory has already been rebuilt,
recover the saved artifacts for this flash or start a new run with a known image. Even symbols shared by the
timer and stream images can have different addresses. Run `. scripts/env.sh` from the repository root in each
terminal. For a separate server and client, start the server in terminal 1 and its matching GDB in terminal 2.

**QEMU timer input (`qemu-m33`).**

```bash
# (QEMU) QEMU starts halted on port 1234
west build -d build/app-qemu-m33 -t debugserver_qemu
# (QEMU) terminal 2
"$ZEPHYR_SDK_INSTALL_DIR/gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gdb" build/app-qemu-m33/zephyr/zephyr.elf -ex 'target remote :1234'
```

**QEMU streamed clip (`qemu-m33-stream`).** Start this target with port 1234 free.

```bash
# (QEMU) terminal 1
west build -d build/app-qemu-m33-stream -t debugserver_qemu
# (QEMU) terminal 2
"$ZEPHYR_SDK_INSTALL_DIR/gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gdb" build/app-qemu-m33-stream/zephyr/zephyr.elf -ex 'target remote :1234'
```

Arm the probes below and continue. When terminal 1 prints `KWS I stream=ready`, use a third terminal for
the PTY open, wait and send commands in section 3.3. Use the `hostS0` PTY printed by this debugger target.

**Board timer input with MCUboot (`frdm-mcuboot`).** Attach to the application domain of the flashed build.

```bash
# (board) attach to the running application
west attach -d build/app-frdm-mcuboot --domain app -r pyocd --no-rebuild
```

On the board, attaching halted the running application, the prints at the end of this section worked, and `detach`
let it run on (`docs/results/debug-guide/08-attach.log`, commands in `08-gdb-cmds.log`): in the console log of that
attach, the R lines, one every 0.1 s, paused once for 1.0 s and then went on to the end of the capture
(`08-console.log`).

**Board timer input without MCUboot (`frdm`).** Choose one of the three connection methods.

```bash
# (board) attach with LinkServer
west attach -d build/app-frdm -r linkserver --no-rebuild
# (board) flash, then debug
west debug -d build/app-frdm -r pyocd --tool-opt=-Oreset_type=hardware
# (board) separate pyOCD server in terminal 1 and GDB in terminal 2
west debugserver -d build/app-frdm -r pyocd --no-rebuild
"$ZEPHYR_SDK_INSTALL_DIR/gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gdb" build/app-frdm/zephyr/zephyr.elf -ex 'target remote :3333'
```

The LinkServer commands in this section were not run: LinkServer is not installed on the build host.

`west debug` programs the image from GDB (`load`) after a halt and a reset. On the board, without the `--tool-opt`
option, the reset let the application boot again (its banner is in the console log), `load` then failed in the
flash algorithm's init (`flash init failure`, then `Error finishing flash operation`), and on `continue` the
application stopped in a usage fault (`docs/results/debug-guide/10-west-debug.log`, `10-console.log`).
`scripts/flash.sh` avoids the same failure with a hardware reset before programming. With
`--tool-opt=-Oreset_type=hardware`, `load` programmed the image, GDB stopped in the reset handler (z_arm_reset),
and `continue` booted it (`10b-west-debug.log`, `10b-console.log`). The separate server and GDB pair was run as
well; see the reconnect paragraph below.

**Board streamed clip over USB CDC (`frdm-stream`).** Choose one method for the CDC image flashed in section 2.
Both pyOCD methods below were exercised on CPU0. LinkServer remains untested. Use section 3.3 to identify the USB1 data tty
and the separate VCOM shell. The two short checks below share one boot. Before each send, check effective
write access on the resolved data tty. Send eight frames about 10 ms apart, each encoded with
`kwshost.frame.encode(Frame(TYPE_AUDIO, seq, seq * 10000, [0] * SAMPLES))` (2,704 wire bytes per batch).
Use sequence numbers 0–7 after detaching from `west debug`. Keep that boot running for the separate
server check, then send 8–15 after detaching and stopping the server. Section 3.3's five-loop clip run
uses a separate boot.

```bash
# (board) attach with LinkServer
west attach -d build/app-frdm-stream -r linkserver --no-rebuild
# (board) flash, then debug
west debug -d build/app-frdm-stream -r pyocd --tool-opt=-Oreset_type=hardware
# (board) separate pyOCD server in terminal 1 and GDB in terminal 2
west debugserver -d build/app-frdm-stream -r pyocd --no-rebuild
"$ZEPHYR_SDK_INSTALL_DIR/gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gdb" build/app-frdm-stream/zephyr/zephyr.elf -ex 'target remote :3333'
```

On December 5, `west debug` loaded the CDC image. A temporary breakpoint on `cmd_stats`, followed by
`continue` and a VCOM `kws stats` request, stopped CPU0 in the shell handler. The ring and decoder counts
were zero. After `detach`, eight normal audio frames sent over USB1 advanced both VCOM counters
(`rx` and `proc`) to 8. [GDB](../results/debug-guide/10c-cdc-gdb.log) · [VCOM](../results/debug-guide/10c-cdc-console.log)

The separate server then accepted GDB on port 3333 with the same ELF. At the same breakpoint, ring head and
tail, decoder `wire.ok` and scheduler `proc` all read 8. After detaching and stopping the server, another
eight frames advanced both VCOM counters to 16, with zero drops and an empty ring.
[Server](../results/debug-guide/11e-cdc-server.log) · [GDB](../results/debug-guide/11e-cdc-gdb.log) ·
[VCOM](../results/debug-guide/11e-cdc-console.log) · [Image, commands and USB1 access checks](../results/debug-guide/README.md#usb1-debugger-checks)

**Board streamed clip over VCOM (`frdm-stream-vcom`).** Keep the manual VCOM logger from section 3.3
running. After it captures this boot's ready line, connect with the pair below. Arm the probes, continue,
then run the manual VCOM sender from section 3.3. The board-test harness starts a separate boot.

```bash
# (board) separate pyOCD server in terminal 1 and GDB in terminal 2
west debugserver -d build/app-frdm-stream-vcom -r pyocd --no-rebuild
"$ZEPHYR_SDK_INSTALL_DIR/gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gdb" build/app-frdm-stream-vcom/zephyr/zephyr.elf -ex 'target remote :3333'
```

**Reconnect to CPU0 with the separate pyOCD server.** After disconnecting GDB, check terminal 1. With
the default settings, the CPU0 listener closes and pyOCD can keep serving CPU1. If the server is still in
the foreground, press Ctrl-C there and wait for the shell prompt. Restart the same server command, wait for
the CPU0 listener on port 3333, then run its matching GDB command again in terminal 2.

On the board, with `frdm` and with `frdm-stream-vcom`: the server listened on 3333 for core 0 and on 3334 for core
1 (`docs/results/debug-guide/11a-server1.log`). GDB on 3333 read CPU0's variables, `wire` on the stream image
(`11b-gdb1.log`). After GDB detached, the server stayed in the foreground with 3333 closed and 3334 still open, and
a second `target remote :3333` without a restart timed out (`11a-steps.log`, `11a-gdb2.log`). Ctrl-C in the
server's terminal ended it within 0.3 s, and the restarted server took the next GDB connection on 3333
(`11c-steps.log`, `11c-server1.log`, `11d-steps.log`).

Breakpoints and watchpoints. The last two columns say what happened when each was tried on QEMU's gdbstub with a
live target (`qemu-m33` for the timer path, `qemu-m33-stream` for the stream path, under `kws inject 250` where a drop
was needed) and on the board (`frdm-mcuboot` for the timer path under `kws inject 250`,
`docs/results/debug-guide/12b-gdb.log`; `frdm-stream-vcom` for the stream path, `07-gdb.log`). "Stopped" means it was
set and the target stopped on it (or, for `dprintf`, printed). "Set, did not fire" means gdb accepted it and the
counter stayed constant during that run. On the board a watchpoint stops as `Program received signal SIGTRAP`,
without gdb's "Old value" and "New value" lines: print the watched expression to read its new value.

| Command | Stops when | Then look at | On QEMU | On the board |
|---|---|---|---|---|
| `break kws_ring_produce_drop` | a frame meets a full ring | `bt` (which producer: `tick` or `stream`), `print seq`, `print kws_ring` | stopped (timer) | stopped (timer) |
| `watch kws_ring.drop` | every drop | `kws_ring.drop_first_seq`, `kws_ring.drop_last_seq` | stopped (timer) | stopped (timer) |
| `watch 'consumer.c'::sched.st.lost_seq` | the consumer counts a hole | `'consumer.c'::sched.next_seq`, `'consumer.c'::sched.last_gap_seq`, `bt` | stopped (timer) | stopped (timer; stream) |
| `break kws_sched_on_frame if s->have_seq && seq != s->next_seq` | the consumer takes a frame that is not the expected one | `print seq - s->next_seq` | stopped (timer) | stopped (timer) |
| `break kws_sched_decide if full > 0 && backlog > s->skip_backlog` | a window is about to be skipped for backlog | `print backlog` | stopped (timer) | stopped (timer) |
| `watch report_lost` | a report message is dropped | `print report_q.used_msgs` | set, did not fire (no report message was lost) | not tried alone (with six watchpoints set, gdb could not insert it) |
| `watch 'producer_stream.c'::rx_ovr` | stream bytes are lost before the decoder | `print rx_bytes` | set, did not fire (no stream byte was lost) | not tried |
| `watch wire.crc` | a stream frame fails its CRC | `print wire` | stopped (stream; one frame with a bad CRC sent from the host) | not tried |
| `break kws_ring_produce_commit` | a frame enters the ring | `print kws_ring.slots[kws_ring.head & kws_ring.mask].seq` (the frame being committed) | stopped (stream) | not tried as a breakpoint; the `dprintf` on it in the trace below printed (timer; stream) |
| `break tick`, `break handle_frame`, `break run_window`, `break kws_infer_run` | that stage runs | `bt`, locals | stopped (timer) | stopped (timer) |
| `break uart_isr`, `break kws_wire_rx_feed`, `break handle_frame` | that stage runs | `bt`, locals | stopped (stream) | not tried |
| `dprintf kws_ring_produce_drop,"drop seq=%u drop=%u\n",seq,r->drop` | prints every drop and resumes | the dropped seqs in order | printed (timer) | printed (timer) |

To stop on one particular frame, add a condition, for example `break kws_ring_produce_drop if seq == <n>`. Every hit
of a conditional breakpoint, or of one with an ignore count, still halts the core while gdb evaluates it, so on a
path that runs 100 or more times a second it slows the target down. On the board, with
`break kws_sched_on_frame if s->have_seq && seq != s->next_seq` armed on the timer image and its condition never
true, the S lines' `run` went from 440 to 470 in 18.9 s, against 10 windows a second before arming it and after
the detach (`docs/results/debug-guide/12c-console.log`, times in `12c-steps.log`).

To trace the first missing frame, start a fresh run. On QEMU, enter `tbreak main` at the initial reset halt,
then `continue` to that breakpoint. On the board, halt before enabling the timer overload or sending the stream
clip. Use an unused GDB log filename for each run. Arm both producer probes and the consumer watch together,
then resume:

```
set logging file producer-before.txt
set logging enabled on
dprintf kws_ring_produce_commit,"commit seq=%u\n",r->slots[r->head & r->mask].seq
dprintf kws_ring_produce_drop,"drop seq=%u drop=%u\n",seq,r->drop
watch 'consumer.c'::sched.st.lost_seq
continue
```

On the timer image, enter `kws inject 250` as soon as the console prompt is available and check for
`kws: inject 250 ms`. With the commit `dprintf` armed, every frame halts the core while GDB prints, and the target
runs slowly: on the board the S lines, one a second without the debugger, came 6.0 to 7.2 s apart
(`docs/results/debug-guide/12a-try2-console.log`). Characters sent to the console can be lost then: sent at one
character every 5 ms, the command reached the shell twice with letters of `inject` missing, and the shell printed its
help (same log); sent at one character every 0.3 s, it was taken (`12a-console.log`). Type the command slowly and
retype it if the confirmation does not come. On the stream image, start the sender after `KWS I stream=ready`. At the first
increase in `lost_seq`, save the stack and the missing range as described in section 5. Keep the producer output
leading up to that stop with the same run.

At a stop after ring initialization, inspect the ring, its level, the scheduler, the injection delay and
the report queue. The scheduler's `inflight_seq` refers to the active inference only while `inflight` is set.

```
print kws_ring
print kws_ring.head - kws_ring.tail
print 'consumer.c'::sched.st
print 'consumer.c'::sched.inflight_seq
print inject_ms
print report_q.used_msgs
```

When the ring level is positive, read the oldest and newest queued sequences, then the oldest frame's commit
time in cycles and its input flag (1 for stream, 0 for timer):

```
print kws_ring.slots[kws_ring.tail & kws_ring.mask].seq
print kws_ring.slots[(kws_ring.head - 1) & kws_ring.mask].seq
print kws_ring.slots[kws_ring.tail & kws_ring.mask].t_rx
print kws_ring.slots[kws_ring.tail & kws_ring.mask].flags
```

On the timer image, inspect the producer's sequence counter. The timer increments it at the end of each tick:

```
print 'producer_timer.c'::seq
```

On the stream image, inspect the decoder and the receive byte-ring overrun count:

```
print wire
print 'producer_stream.c'::rx_ovr
```

Cautions:

- The host keeps sending while the core is halted. Even a `dprintf` that resumes automatically can change timing
  and cause receive loss on the stream path. Use the trace to locate events in that run. Collect the timing
  and accounting comparison in separate runs with the debugger detached.
- The core has only a few hardware watchpoint comparators; use one or two watchpoints at a time (gdb reports when it
  cannot insert one). On the board, pyOCD reports 4 hardware watchpoints and 8 hardware breakpoints for each core
  (`docs/results/debug-guide/12b-server.log`). With six watchpoints set, `continue` failed with "Could not insert
  hardware watchpoint 3" and "... 6" (`12b-gdb.log`). Breakpoints in flash are hardware breakpoints too (gdb:
  "automatically using hardware breakpoints for read-only addresses").
- The images are built for size (Zephyr's default, `CONFIG_SIZE_OPTIMIZATIONS=y` in the build's `zephyr/.config`).
  `handle_frame`, `run_window` and `deliver` are inlined (gdb still breaks on them), and some arguments show as
  `<optimized out>` (on QEMU, `run_window`'s `seq` and `t_rx` did). The arguments used in the conditions above
  (`seq`, `s`, `full`, `backlog`, `r`) were readable at those breakpoints on QEMU and on the board
  (`docs/results/debug-guide/12b-gdb.log`).

## 5. Receive, queue or inference?

Use the counters to find a gap. For per-frame evidence, arm the trace in section 4.6 before applying the overload.

1. **Where is the input hole?** Look for an increase in `lost` between S lines. R lines with `gap=1` identify
   reported windows that overlap a hole. In a fresh run, a watch on `'consumer.c'::sched.st.lost_seq` stops at
   the first counted hole. At that stop `next_seq` still holds the first missing seq, and the `seq` argument of
   `kws_sched_on_frame` is the first frame after the hole.
2. **Did the device receive those frames?** Compare the total sent with the observed `rx` using section 3.3.
   If a VCOM capture ends on an older S line, that difference alone cannot locate a missing frame.
   A change in `rx_ovr` shows bytes lost at the receive buffer. A change in `wire.crc` shows a CRC
   failure. If `rx_bad` grew, also inspect `wire.proto`, `wire.size`, `wire.cobs` and `wire.overrun` for the other
   decoder rejections. Look up the first missing seq in the producer output **preceding the consumer stop in
   the same run**, within the same stream segment. A matching commit or drop records that the producer saw it.
   Without an entry or other direct evidence, record its upstream fate as unknown. A breakpoint set after
   the consumer stop can only observe later events. When using
   a previous run's seq for a conditional breakpoint, first confirm the new run has a hole at that seq before
   using the hit to explain the hole. Replaying the same clip can produce a different first missing seq.
3. **Did they enter the ring?** For each missing seq, look for its commit or drop entry. Compare the entries with
   `drop`, `dfirst`, `dlast`, `hwm`, `slots=` and the observed `lvl`. The first and last drops bound a range;
   an individual frame inside that range needs its own evidence.
4. **Has the consumer reached the frame after the last drop?** On the timer path, take two adjacent S lines
   from one run with no reset. If `drop` is unchanged and the increase in `rx` exceeds the later `lvl`, compare
   the later `lost` and `drop`. At least one frame accepted since the earlier snapshot has passed through the FIFO.
   Until then, keep both snapshots and sample again. For overload recovery, section 3.2 also requires unchanged
   `miss` and a later `lvl` of at most 10. On the stream path, check `old` and `rst`. A final drop can have
   no following frame to expose the hole. At a stop, inspect the queued slots between `tail` and `head`.
5. **Was a window skipped, late or missing from the log?** A jump in `w` within one stream segment identifies
   a gap in the recorded results. The `gap` flag describes the input of each *printed* window. Take S lines that
   bracket the jump, with no reset or restart between them. Compare the increases in `run` and `skip` and count
   the R lines between those same snapshots. An increase in `skip` counts scheduler skips. If `run` grew by
   more than the number of R lines, some executed windows have no result in that capture. Check `rep_lost`
   for report-queue timeouts and check the console capture for missing or malformed lines. The firmware reads
   `rep_lost` at print time and it counts all message types, so record an individual window's cause as unknown
   until a trace identifies it. Use `kws_sched_decide` to observe the run/skip decision for a particular window.
   For a late result, compare `t_res - t_last` (microseconds) with 100,000. The same R line's `inf_us`
   measures the inference interval including any injected sleep. Compare with a pre-injection R line to see
   how much the interval grew.

Write down the first missing seq, its last observed producer event (or unknown), and the consumer's `bt` and
counters at the stop.

## 6. After a fix: rerun the same audio and compare

- Same input: the same clip (`clip=` in the V line, or the same `--clip` file, `--rate` and `--loops`), the same
  image settings (`slots=` in the V line, the same `CONFIG_KWS_*` options), the same overload (the `kws inject` value
  and hold time, or the same harness test), counted from boot or from a `kws reset` at the same point.
- Keep the log from before the fix, flash the fixed image, repeat the identical commands and keep the new log; the
  V line's `git=` tells the two apart.
- Earlier board runs of the same tests, with their logs, are in `docs/results/m2.md` ("Slow consumer") and
  `docs/results/m1.md` (the stream at 2x). They record the board's counters under this overload, so read them after
  the episode, as a third column to compare with.
- Apply section 3.3 to **each** stream log separately. Use `--sent N` with that run's total only when the last S
  accounts for the end of input. For an inconclusive VCOM run, keep the initial and extra sends and the observed
  counters alongside the other run's figures. Leave its exact loss cell blank. Timer input also leaves that cell blank.

```bash
cd host
python -m kwshost check --log ../run-before.log
python -m kwshost check --log ../run-after.log
python -m kwshost report --log ../run-before.log --title before
python -m kwshost report --log ../run-after.log --title after
```

- Rerun the harness tests that cover the path (`test_slow_consumer`, `test_dropped_seq_range`,
  `test_stats_and_reset_under_overload`, `test_stream_2x`), the QEMU self-test (`bash scripts/ci.sh board-selftest`)
  and `bash scripts/ci.sh fast`.
- Record both logs under `docs/results/` with a table like this one:

| | before | after |
|---|---|---|
| V line `git=`, `slots=`, `clip=` | | |
| input (clip, rate, `kws inject` value, hold) | | |
| first and last missing seq | | |
| producer entry for the first missing seq, consumer stop and `bt` from that run (unknown if unobserved) | | |
| stream frames sent (initial, extra, total) | | |
| last S observed (`rx`, `lvl`, `drop`, `lost`, `rx_bad`, `rx_ovr`) | | |
| exact transport loss and the observation that establishes it | | |
| timer S pair used for recovery (changes in `rx`, `drop` and `miss`, plus the later `lvl`) | | |
| S pair around a result gap (changes in `run`, `skip` and `rep_lost`, plus the number of R lines between them) | | |
| `skip`, `miss`, `rep_lost`, `hwm` | | |
| `kwshost check` result, `gap_windows`, latency P99 | | |
