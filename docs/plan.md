# H2 kws-firmware (continuous keyword spotting on FRDM-MCXN947) Implementation Plan

> Steps use checkbox (`- [ ]`) syntax; tick them in this file as you go and commit the ticks with the work. Every task
> is marked **[host]** (no board needed) or **[board]** (needs the FRDM-MCXN947 on USB). Do all [host] tasks first.

**Goal:** A Zephyr firmware for the NXP FRDM-MCXN947 that runs keyword spotting continuously on 10 ms audio frames,
with a written buffer-ownership and overload policy, frame accounting (received / processed / dropped, queue high-water
mark, missed deadlines), two input paths using one sequenced frame format, MCUboot test/revert gated by an inference
self-test, and a CPU vs Neutron NPU comparison. Every performance number is measured on the real board.

**Architecture:** A producer (timer ISR replaying a known clip from a flash partition, or the USB/serial receive path)
writes 160-sample frames into a fixed-slot single-producer/single-consumer ring (zero copy, explicit slot ownership).
One inference thread consumes frames, computes MFCC columns incrementally (one 32 ms column per 20 ms hop) into a
49-column feature ring, and every 100 ms decides by a written policy whether to run the INT8 DS-CNN (TFLM +
CMSIS-NN, later Neutron) on the newest 1 s window or skip it. Results and counters go through a message queue to a
low-priority report thread that prints one line per result. Pure logic lives in `lib/kwscore/` (no Zephyr kernel calls
beyond atomics) so twister runs it on QEMU Cortex-M; the host side (`host/kwshost/`) sends frames, checks sequences
and parses results; `ml/` trains, quantises and checks the model on the host and generates the C arrays and the
expected results of the known clip.

**Tech Stack:** Zephyr v4.5.0 (manifest pins below), Zephyr SDK 1.0.1 (arm-zephyr-eabi GCC + host tools), MCUboot via
sysbuild, TensorFlow Lite Micro with CMSIS-NN kernels, CMSIS-DSP for the FFT, NXP `hal_nxp` with the Neutron blobs
(`west blobs fetch hal_nxp`); twister on `qemu_cortex_m3` and `mps2/an521/cpu0`; Python 3.12 via `uv` (west, pyocd,
pytest, pyserial in `.venv`; TensorFlow 2.21 + ai-edge-litert in the separate `ml/` uv project); pyocd or LinkServer
for flashing; mcumgr (SMP) for DFU.

**Spec:** the portfolio design specification (external to this repository), sections 1–5 and the H2 section
(binding: the four milestones and
their acceptance checks, the two input paths, the decisions in section 2, in particular item 6: the on-board
debugging episode is done by hand).

## Pinned versions (record actual values in `docs/versions.md` in Task 1)

| Component | Pin | Why |
|---|---|---|
| Zephyr | `v4.5.0` (released 2026-10-28) | current release; has `samples/boards/nxp/tflm_neutron` for `frdm_mcxn947/mcxn947/cpu0` and `usbd` support for the board |
| Zephyr SDK | `1.0.1` (= `SDK_VERSION` of Zephyr v4.5.0) | minimal bundle + `arm-zephyr-eabi` + host tools (QEMU, dtc) |
| MCUboot | `725d63c9d5bc1bb572d802e7a768daf504186daf` (from Zephyr v4.5.0 `west.yml`) | sysbuild bootloader |
| hal_nxp (incl. Neutron blobs) | `a8b437ef366ff9a6f9bee3377dc189c4d2623f5b`; blobs per its `zephyr/module.yml`, checksums recorded | MCUX drivers, Neutron driver/firmware |
| tflite-micro | `43b2a106a391dd8a099ac47f2ae858630a397264` (Zephyr v4.5.0 `submanifests/optional.yaml`) | TFLM runtime |
| cmsis-nn | `73591f72850bfebe95c6f30f6e75a773abb711cd` | optimised INT8 kernels |
| cmsis_6 / cmsis-dsp | revisions from the same `west.yml` | core headers, FFT |
| TensorFlow / LiteRT | `tensorflow==2.21.0`, `ai-edge-litert==2.4.0` (Python 3.12) | training, INT8 conversion, host interpreter |
| Dataset | Google Speech Commands v0.02 (`download.tensorflow.org/data/speech_commands_v0.02.tar.gz` + `speech_commands_test_set_v0.02.tar.gz`), sha256 recorded | standard KWS benchmark, 12-class task |

**Model and features (decided here, per design section 8):** DS-CNN-S (the MLPerf Tiny KWS architecture: Conv 10×4
64 ch stride 2, 4 depthwise-separable blocks of 64 ch, average pool, FC 12), trained here on Speech Commands v0.02,
12 classes (yes, no, up, down, left, right, on, off, stop, go, `_silence_`, `_unknown_`), official validation/test
lists. No pretrained INT8 model is used because its MFCC front end (tf.signal) would have to be reproduced bit for
bit in C; owning both sides lets the C front end be checked against the Python one. Features: 16 kHz, 512-sample
Hann window (32 ms), 320-sample hop (20 ms = 2 input frames), 512-point real FFT, power spectrum, 40 mel bands
20–7600 Hz, `log(mel + 1e-6)`, DCT-II → 10 coefficients; 1 s window = 49 columns → input 49×10 INT8. Inference stride
100 ms (10 frames, 5 new columns). Targets: float test accuracy ≥ 92 %, INT8 within 1.0 point of float, INT8 with the C
front end within 0.5 point of INT8 with the Python front end. Training uses the GPU under
`flock /var/tmp/rtx4090.lock`.

## Global Constraints

- Repository `kws-firmware`, branch `main`. Never write outside it; `mxcore` and `mxcore-accel`
  belong to other projects. Never push, never sudo.
- West workspace: topdir is the repo itself (`west init -l manifest`), projects go under `external/` (git-ignored),
  toolchains under `.tools/` (git-ignored), dataset under `data/` (git-ignored). Python venv `.venv` (Zephyr + host
  tools), `ml/` is its own uv project (`uv run --locked --directory ml ...`).
- Long builds log to `build/logs/<task>.log`; only summaries are printed.
- Pure logic (`lib/kwscore/`) has no kernel dependency beyond `<zephyr/sys/atomic.h>` so the same code runs in ztest on
  QEMU and in the firmware. Expected model outputs only come from `ml/` (host interpreter); firmware tests compare.
- Every number in `docs/results/` states board, core clock, model hash, input, firmware version + git commit, and the
  command that produced it. No performance numbers from QEMU (design: performance numbers are real-board only); QEMU
  runs are functional checks.
- Commit after each task with `h2: <task>`; no trailer lines.
- `STATUS.md` first line: `STATE: RUNNING|WAITING-BOARD|BLOCKED|WAITING-USER|DONE`, then current task and one note.

## Design decisions this plan fixes (the part that is ours, listed in the README)

1. **Frame ownership.** Frames live in a static pool of `KWS_RING_SLOTS` (default 32 = 320 ms) slots of
   `struct kws_frame`. A slot is owned by the producer between `produce_begin` and `produce_commit`, by the consumer
   between `consume_peek` and `consume_release`, and by nobody otherwise. The producer (the timer ISR, or on the
   stream path the stream thread, which runs above the consumer's priority) only: takes a free slot, copies 160
   samples (320 B) from the clip partition or a decoded wire frame, stamps `seq` and the cycle counter, commits.
   No allocation, logging, or inference in ISR context.
2. **Overload policy (two levels, both counted).**
   - *Frame level (hard, in the producer):* ring full → the **incoming (newest) frame is dropped** (`drop_ring++`, first and
     last dropped seq recorded, reported as `dfirst`/`dlast` on the S line). Drop-newest keeps ownership simple (the
     producer never reclaims a slot the consumer may hold). The consumer sees the hole as a sequence gap.
   - *Window level (soft, in the consumer):* before each scheduled inference, if the backlog is more than
     `KWS_SKIP_BACKLOG` frames (default 10 = one stride) the window is **skipped** (`win_skip++`) and the consumer only
     ingests frames (features stay current) until it is caught up. At most one inference is in flight.
   - *Report queue:* results, S snapshots and feature dumps go to the low-priority report thread through a
     32-message queue. A post that finds it full waits up to `KWS_REPORT_WAIT_MS` (default 250 ms) for a slot, and
     that wait counts as backlog like inference time, so overload ends in skipped windows rather than in computed
     results being dropped. A message is lost (`rep_lost`) only when no slot frees within that time.
   - *Gaps:* missing frames (from either level or the input path) are replaced by silence in the feature pipeline so
     windows stay time-aligned; every result whose window overlaps a gap carries `gap=1`.
3. **Accounting.** `rx` (frames the producer offered), `proc` (frames the consumer released from the ring,
   including the ones it discards as old), `drop_ring`, `lost_seq` (gaps seen by the consumer), `ring_hwm`,
   `win_run`, `win_skip`, `win_miss` (S line names in Interfaces). Invariant checked in tests and on the board:
   `rx == proc + drop_ring + ring_level`. On the timer path, once the ring has drained, `lost_seq` is at least
   `drop_ring`: every offered frame has the next seq and frames keep coming, so the consumer has seen the frame
   after every hole. On the stream path `lost_seq` may stay below `drop_ring` with the ring empty, because the host
   decides the next seq: a drop just before the host stops, or just before a restart, is not counted as a hole.
   Every S line is checked for that identity and, on the timer path, `lost <= drop`; the timer lower
   bound (a drained ring has `lost >= drop`) and the stream transport bound (`lost <= drop` plus frames
   the host sent but the device did not count) are final-line rules.
   Deadline of window *w* = receive time of its last frame + 100 ms; a result
   after that is a miss.
4. **Upgrade self-test.** A test image is confirmed only after it has processed the known clip and produced the
   expected label sequence (Task 12).

## Interfaces (shared by several tasks)

As built. The headers are the reference; this section follows them.

`lib/kwscore/include/kws/ring.h`
```c
#define KWS_FRAME_SAMPLES 160
struct kws_frame { uint32_t seq; uint32_t t_rx; uint16_t flags; uint16_t reserved;
                   int16_t pcm[KWS_FRAME_SAMPLES]; };                  /* 332 B per slot */
struct kws_ring;   /* slots, mask (cap - 1, cap a power of two), atomic head/tail, producer-owned counters */
struct kws_ring_snap { uint32_t rx, drop, drop_first_seq, drop_last_seq, hwm, level, released; };
void kws_ring_init(struct kws_ring *r, struct kws_frame *slots, uint32_t cap);
uint32_t kws_ring_capacity(const struct kws_ring *r);
struct kws_frame *kws_ring_produce_begin(struct kws_ring *r);   /* NULL when full; counts nothing */
void kws_ring_produce_commit(struct kws_ring *r);               /* rx++, hwm */
void kws_ring_produce_drop(struct kws_ring *r, uint32_t seq);   /* after a NULL begin: rx++, drop++, first/last dropped seq */
const struct kws_frame *kws_ring_consume_peek(struct kws_ring *r); /* NULL when empty; the same slot until release */
void kws_ring_consume_release(struct kws_ring *r);
uint32_t kws_ring_level(const struct kws_ring *r);
uint32_t kws_ring_hwm(const struct kws_ring *r);
void kws_ring_snapshot(const struct kws_ring *r, struct kws_ring_snap *out); /* producer must not run */
void kws_ring_reset_counters(struct kws_ring *r); /* queued frames stay and count as rx; producer must not run */
```
`released` is `tail` since init or the last reset: every frame the consumer took out of the ring, including the
ones the scheduler then discards as old. `rx == released + drop + level` holds after every ring operation.

`lib/kwscore/include/kws/sched.h`: consumer bookkeeping and the window-level policy
```c
enum kws_action { KWS_INGEST, KWS_RUN, KWS_SKIP };
struct kws_stats { uint32_t proc, lost_seq, seq_old, restarts, gaps, win_run, win_skip, win_miss; };
struct kws_frame_verdict { bool discard, start; uint32_t missing, boundaries, full; };
void kws_sched_init(struct kws_sched *s, uint32_t stride, uint32_t window, uint32_t skip_backlog);
struct kws_frame_verdict kws_sched_on_frame(struct kws_sched *s, uint32_t seq);   /* every released frame */
enum kws_action kws_sched_decide(struct kws_sched *s, uint32_t full, uint32_t backlog, uint32_t last_seq);
bool kws_sched_on_result(struct kws_sched *s, uint32_t t_last_rx, uint32_t t_result, uint32_t deadline); /* true: miss */
bool kws_sched_window_has_gap(const struct kws_sched *s, uint32_t last_seq);
bool kws_sched_inflight(const struct kws_sched *s);
void kws_sched_reset_stats(struct kws_sched *s, bool have_drop_seq, uint32_t seq);
```
- `kws_stats.proc` counts frames the scheduler accepted. The S line's `proc` is the ring's `released`, so
  accepted = `proc` - `old`. `rx`, `drop`, `hwm` and the dropped-seq range are the ring's counters, not the
  scheduler's.
- `on_frame` with d = seq - next expected seq (signed 32-bit, so it wraps): d > 0 is a hole of d frames
  (`missing`, `lost_seq += d`, `gaps++`; the caller fills it with silence, at most one window); -window <= d < 0 is
  an old or duplicate frame (`discard`, `seq_old++`); d < -window starts a new stream (`restarts++`, `start`,
  warm-up again). `start` is also set on the first frame after init. Boundaries fall on
  seq % stride == stride - 1, and `full` counts the boundaries whose window was full.
- `decide` is called once per verdict with `boundaries > 0`. `full == 0` is warm-up (`KWS_INGEST`). Otherwise the
  `full - 1` older full windows that closed inside the step are skips, and the newest is `KWS_SKIP` when the
  backlog is above `skip_backlog` or an inference is in flight, else `KWS_RUN` (one inference marked in flight).
- `on_result` closes the inference; a miss is t_result - t_last_rx > deadline (same tick unit, wrap-safe).
- `reset_stats` zeros the counters for `kws reset`. With `have_drop_seq`, holes at or before `seq` (the ring's
  newest dropped seq before the reset) are not counted again; the window accounting is unchanged.
- A new host session from seq 0 is a restart only when the session before it sent more than one window
  (100 frames): `next_seq` is then more than 100 ahead. After a session of 100 frames or fewer, the new
  session's frames up to the old position are discarded as `old`, and from there the old stream continues (no
  restart, no warm-up, no R lines for the discarded frames). Control frames do not mark a session start: the
  device ignores them. To start a new stream after a short session, reboot the device, or start the next session
  more than one window behind where the last one stopped (seq is modulo 2^32); a start ahead of it is a hole.
  `kwshost send` always starts at seq 0, so with it that means a reboot; `FrameSender(seq0=…)` can start behind.

`lib/kwscore/include/kws/frame_wire.h`: the one wire format for host-to-device frames (little-endian,
COBS-framed, `0x00` delimiter)
```
u16 magic 0x464B ('KF') | u8 version 1 | u8 type (1 audio, 2 control) | u32 seq | u32 t_host_us | u16 n (<= 160) |
i16 pcm[n] | u16 crc16-CCITT(0xFFFF) over all previous bytes          → 336 B raw at n = 160, ≤ 339 B on the wire
```
`int kws_wire_decode(const uint8_t *cobs, size_t len, struct kws_wire_frame *out)` returns 0 or a negative error:
`-EILSEQ` bad COBS, `-EMSGSIZE` length and `n` disagree (or `n` > 160), `-EPROTO` magic or version, `-EBADMSG`
CRC. The stream decoder (`kws_wire_rx_feed`) counts each cause and resynchronises at the next delimiter; their
sum is the S line's `rx_bad`. The device zero-pads a short audio frame (the end of a host clip) to 160 samples and
ignores control frames (none are defined for it). Python mirror in `host/kwshost/frame.py`; both are tested
against the same golden vectors `tests/vectors/wire_*.bin`.

Device output lines go to the console: the MCU-Link VCOM (LPUART4) on the board, the console UART on QEMU. The CDC ACM
stream image (`frdm-stream`) keeps the console and shell on the VCOM; the VCOM stream image (`frdm-stream-vcom`)
receives frames on that same UART, with the shell off. One line per record, parsed by `host/kwshost/results.py`:
```
KWS V fw=<semver> git=<12-hex commit>[-dirty] slot=<0|1|-1|-2> img=<confirmed|test|none> clk=<hz> model=<sha8> clip=<crc32|none> slots=<n>
KWS R w=<win> seq=<seq> top=<idx> lbl=<name> score=<int8> t_last=<us> t_res=<us> inf_us=<us> gap=<0|1> miss=<0|1>
KWS S rx= proc= drop= lvl= lost= hwm= run= skip= miss= ram_arena= stack_min= rx_bad= rx_ovr= old= rst= rep_lost= dfirst= dlast= t_up= t_busy= t_fe= t_inf= t_rep=
KWS U st=<running|pass|fail> checked= bad= first_bad_w=<w|-1> got= want= act=<confirmed|confirm_failed|reboot|unconfirmed|none> err=<errno>
KWS F w=<win> <490 INT8 values>
KWS E <text>
KWS I stream=ready
```
- **V** (boot, and `kws version`): `slot` is the running MCUboot slot, -1 in an image without MCUboot, -2 when the
  active flash area is neither slot; `img` is `none` without MCUboot. `clk` is the kernel's hardware cycle clock.
  `clip` is the CRC-32 of the clip a timer image replays, `none` in a stream image (`kwshost check` takes the input
  path from it). `slots` is `KWS_RING_SLOTS`.
- **R** (one per window run): window w ends with frame seq 10 w + 99. `seq` is the frame the window ran on, which
  is 10 w + 99 except for a gap window: the newest window that closed inside a hole runs on the first frame after
  the hole, keeps that frame's seq (off the grid) and has w = floor((seq + 1) / 10) - 10. `gap=1` marks a window
  that contains silence-filled frames; such windows are counted, not compared with `expected_results.csv`.
  `t_last` is the time the producer committed the frame the window ran on and `t_res` the time the result was
  ready, both µs since boot from the 64-bit cycle counter. `inf_us` is `t_res` minus the start of `kws_infer_run`,
  so it includes the `kws inject` delay; with inject 0 (the Task 11 latency runs) it is the `kws_infer_run` time:
  `Invoke` plus copying the 490-byte input in and the 12 scores out (a failing call also includes its error print).
  `miss=1` when `t_res - t_last` exceeds the 100 ms deadline (one stride).
- **S** (every `KWS_STATS_EVERY` = 10 windows run, and on `kws stats`); counters since boot or the last
  `kws reset` unless noted:

  | Field | Meaning |
  |---|---|
  | `rx` | frames the producer offered: committed + dropped (frames still queued at a reset count) |
  | `proc` | frames the consumer released from the ring, including the `old` ones it discarded; accepted = `proc - old` |
  | `drop` | frames dropped because the ring was full (the incoming frame) |
  | `lvl` | frames in the ring at the snapshot; `rx == proc + drop + lvl` |
  | `lost` | missing seqs, every seq of each hole (holes from ring drops or the input path); the consumer fills at most one window of a hole with silence. After `kws reset`, missing seqs at or before the ring's newest pre-reset drop are not counted again (`drop` had them) |
  | `hwm` | ring high-water mark |
  | `run` `skip` `miss` | windows run, skipped, run but past the deadline |
  | `ram_arena` | TFLM arena bytes used |
  | `stack_min` | unused bytes of the inference thread's stack (its low-water mark) |
  | `rx_bad` `rx_ovr` | stream path: frames the wire decoder rejected, bytes the UART ISR could not store; 0 on the timer path; since boot (`kws reset` keeps them) |
  | `old` | frames discarded as old or duplicate (at most one window behind) |
  | `rst` | stream restarts (a frame more than one window behind) |
  | `rep_lost` | report-queue messages (results, inference-failure messages, S lines, feature dumps) for which no slot freed within `KWS_REPORT_WAIT_MS`; since boot |
  | `dfirst` `dlast` | first and newest dropped seq; 0 when `drop` is 0 |
  | `t_up` `t_busy` `t_fe` `t_inf` `t_rep` | stage timing, µs over the same interval (`KWS_STAGE_TIMING`, default on; all 0 when off). `t_up` wall time; `t_busy` CPU time of every thread except idle (an interrupt counts with the thread it interrupted); `t_fe` consumer wall time in the front end (MFCC columns, silence fill, quantising the window); `t_inf` consumer wall time in `kws_infer_run` (`Invoke` plus the input and output copies; a failing call returns before the copies that follow the failure) plus, when it fails, the error print; not the inject delay, not the arg-max; `t_rep` report-thread execution time printing lines. `t_fe` and `t_inf` include interrupts and the stream thread that preempt the consumer. The three do not overlap; `t_busy - t_fe - t_inf - t_rep` is the rest (consumer bookkeeping and posting, the shell, the stream thread while the consumer waits, the report thread outside printing, the scheduler, interrupts landing in those). The timer producer is an interrupt, so it falls mostly in idle or in `t_fe`/`t_inf`. |

- **U** (images with `KWS_SELFTEST`, once decided, and on `kws selftest`): the upgrade self-test over the first
  30 counted windows: non-gap windows with a result, and every window whose inference failed, which counts as a
  mismatch with `got=255`. `act`: `confirmed` (pass on an unconfirmed MCUboot image), `confirm_failed` (pass, but
  `boot_write_img_confirmed()` returned `err`), `reboot` (fail on an unconfirmed image with
  `KWS_SELFTEST_REBOOT`: MCUboot reverts), `unconfirmed` (fail without `KWS_SELFTEST_REBOOT`, so the image reverts
  at the next reset; every MCUboot image here builds with it on), `none` (image already confirmed, or no MCUboot).
- **F** (after `kws features`): the INT8 model input of window w, 49 columns × 10 coefficients, oldest column first.
- **E**: free text, a device-side failure (init or producer start, model schema, arena or I/O,
  `infer failed seq=<seq>`: that window posts no R line, and the upgrade self-test counts it as a mismatch with
  `got=255`; a deadline miss of that window shows only in the S line's `miss` count). `kwshost check`
  fails on it.
- **I**: printed once by stream images when the stream UART's RX is enabled; the host must not send before it.

`#` lines in harness logs are notes the parsers skip. A KWS line may follow the shell prompt on the same console
line, and a harness log line may start with the host arrival time; the parsers accept both.

Memory layout (internal 2 MB flash, 8 KB sectors; replaces the board default 80 K + 2×984 K; as built in Task 2, MCUboot mode swap-using-offset):

| Partition | Offset | Size | Content |
|---|---|---|---|
| `mcuboot` | 0x000000 | 80 K | MCUboot |
| `image-0` | 0x014000 | 768 K | primary slot (app + TFLM + model) |
| `image-1` | 0x0D4000 | 768 K | secondary slot (DFU target) |
| `audio` | 0x194000 | 432 K | known clip, raw int16 (≤ 13.8 s), flashed once, not part of the image |
| (`storage`) | external QSPI | 8 MB | board default `storage_partition` in the Winbond QSPI flash (settings / NVS), unchanged |

SRAM: 320 K for cpu0. Budget: ring 32×332 B ≈ 10.4 K; feature ring 49×10 floats ≈ 2 K; TFLM arena ≤ 64 K; stacks
≈ 16 K; USB buffers ≈ 8 K. Task 6/7 check the real numbers against this table; if MCUboot swap mode needs an extra
sector in a slot, adjust and record.

## Review Focus

1. Ring full while the consumer holds a slot → the newest frame is dropped, the held slot is never overwritten, and
   `rx == proc + drop_ring + level` holds (Task 3 `test_full_drops_newest`, `test_invariant_random`).
2. Sequence gap (dropped or lost frames) → the next result has `gap=1`, windows stay time-aligned, `lost_seq` equals
   the hole size (Task 3 `test_gap_counts` for the counts, `test_gap_boundaries_count_as_skips` and
   `test_hole_longer_than_window` for the gap flag and the windows inside the hole, Task 6 QEMU `gap` check, Task 10
   board).
3. Slow consumer: backlog grows past one stride → windows are skipped, never more than one inference in flight; after
   the slowdown ends the backlog returns to ≤ 1 stride within a measured time (Task 3 `test_skip_then_recover`,
   Task 11 board).
4. Wire decoding rejects a bad CRC, wrong magic, truncated frames, and resynchronises at the next delimiter (Task 4
   `test_resync_after_garbage` in both C and Python).
5. MCUboot: a correctly signed image whose self-test fails is not confirmed and the board is back on the old version
   after the next reset (Task 12).

---

## Milestone 0 — start-up

### Task 1: Workspace and toolchain [host]

**Files:** Create `manifest/west.yml`, `scripts/setup-tools.sh`, `scripts/env.sh`, `pyproject.toml` (host tools),
update `.gitignore` (`external/`, `.west/`), `docs/versions.md`.

- [x] `manifest/west.yml`: import zephyr `v4.5.0` with `path-prefix: external` and a `name-allowlist` (cmsis_6,
  cmsis-dsp, cmsis-nn, hal_nxp, mcuboot, tflite-micro, picolibc, mbedtls, zcbor, segger, libmetal if needed);
  `tflite-micro` added explicitly at the pinned revision.
- [x] `scripts/setup-tools.sh` (idempotent): `uv venv --python 3.12 .venv`; install west, Zephyr's
  `scripts/requirements-base.txt`/`-build-test.txt`/`-run-test.txt`, pyocd, pytest, pyserial; `west init -l manifest`,
  `west update`, `west blobs fetch hal_nxp`; download Zephyr SDK 1.0.1 minimal + arm toolchain + host tools from the
  GitHub release into `.tools/`, verify against the sha256 values kept in the script (the ones in `docs/versions.md`,
  which match the release's `sha256.sum`), register with `setup.sh -c`.
- [x] `scripts/env.sh` exports `ZEPHYR_BASE`, `ZEPHYR_SDK_INSTALL_DIR`, PATH (venv, SDK host tools) for scripts.
- [x] Verify: `west build -b qemu_cortex_m3 external/zephyr/samples/hello_world` builds and `west build -t run`
  prints the banner (log `build/logs/t1-hello.log`); `west build -b frdm_mcxn947/mcxn947/cpu0` hello_world builds.
- [x] Record all versions/commits/checksums in `docs/versions.md`; commit `h2: workspace and toolchain`.

### Task 2: Application skeleton, version banner and memory layout [host]

**Files:** Create `app/CMakeLists.txt`, `app/prj.conf`, `app/Kconfig`, `app/VERSION`, `app/src/main.c`,
`app/src/version.c`, `app/boards/frdm_mcxn947_mcxn947_cpu0.overlay` (partition table above + `audio` partition),
`app/sysbuild.conf`, `app/sample.yaml`.

- [x] `KWS V` banner at boot from `app/VERSION` + git sha + running slot + image state (MCUboot `boot_is_img_confirmed`
  when built with MCUboot).
- [x] Builds: `qemu_cortex_m3` (prints banner under QEMU), `frdm_mcxn947/mcxn947/cpu0` plain, and with sysbuild +
  MCUboot (`--sysbuild -DSB_CONFIG_BOOTLOADER_MCUBOOT=y`, signing key generated into `.tools/keys/`, git-ignored, its
  public hash recorded).
- [x] Verify: QEMU twister/pytest check of the banner; the frdm build's `zephyr.dts` shows the partition table above;
  sysbuild produces `zephyr.signed.bin` that fits `image-0`. Commit `h2: application skeleton and memory layout`.

### Task 3: Ring buffer, overload policy and frame accounting (twister on QEMU) [host]

**Files:** Create `lib/kwscore/{CMakeLists.txt,Kconfig,zephyr/module.yml}`, `lib/kwscore/include/kws/ring.h`,
`lib/kwscore/include/kws/sched.h`, `lib/kwscore/src/ring.c`, `lib/kwscore/src/sched.c`, `tests/kwscore/ring/`,
`tests/kwscore/sched/` (ztest, `testcase.yaml` with `platform_allow: qemu_cortex_m3 mps2/an521/cpu0`),
`scripts/ci.sh`, `.github/workflows/ci.yml`.

- [x] Tests first (ring): `test_empty_full_boundaries`, `test_full_drops_newest` (consumer holds a slot, producer
  overruns: held slot untouched, drop counted with first/last seq), `test_wraparound_u32_seq`, `test_hwm`,
  `test_invariant_random` (10⁵ random produce/consume steps against a Python-free C model: invariant holds every step),
  `test_isr_producer` (a `k_timer` ISR produces while a thread consumes on QEMU for 2 s; no slot corruption, CRC of each
  frame payload checked).
- [x] Tests first (sched): `test_gap_counts` (seq 0..4 then 9 → missing 4, lost 4, one gap; a duplicate and an
  older seq are discarded as old), `test_gap_boundaries_count_as_skips` (35 frames lost after a full window → the
  newest window runs with a gap, the two that closed inside the hole are skips), `test_seq_wrap`,
  `test_run_every_stride`, `test_skip_when_backlog`, `test_single_inflight`, `test_skip_then_recover` (scripted slow
  then normal consumer: skips counted, backlog back to ≤ stride), `test_deadline_miss`, `test_stats_invariant`.
- [x] Implement `ring.c`, `sched.c` (atomics with explicit barriers: producer publishes `head` after the slot write;
  consumer publishes `tail` after it is done with the slot).
- [x] Verify: `west twister -T tests/kwscore -p qemu_cortex_m3 -p mps2/an521/cpu0` all pass (summary to
  `build/logs/t3-twister.log`); `scripts/ci.sh` runs the same. Commit `h2: ring buffer, overload policy, accounting`.

### Task 4: Wire format and host tools (sender, sequence checker, result parser) [host]

**Files:** Create `lib/kwscore/include/kws/frame_wire.h`, `lib/kwscore/src/frame_wire.c` (COBS + CRC16),
`tests/kwscore/wire/`, `tests/vectors/` (golden vectors), `host/kwshost/{__init__,frame,sender,seqcheck,results,cli}.py`,
`host/tests/test_*.py`.

- [x] Tests first (Python): `test_roundtrip`, `test_golden_vectors` (bytes equal the committed vectors),
  `test_crc_reject`, `test_resync_after_garbage`, `test_sender_cadence` (fake clock: 1000 frames at 10 ms, no drift
  > 1 ms, throughput computed), `test_seqcheck_gaps_dups_reorder`, `test_results_parse` (V/R/S lines, malformed lines
  counted not fatal), `test_latency_stats` (P50/P99/max, miss ratio from R lines).
- [x] Tests first (C ztest): same golden vectors decode on QEMU; `test_resync_after_garbage`; `test_truncated`.
- [x] `kwshost` CLI: `send --port --wav --rate`, `throughput --port`, `check --log` (window alignment, skipped
  windows and the accounting invariant; a `KWS E` line is a device error and fails the check), `report --log`
  (latency table, the S line's own fields, and device errors; markdown for `docs/results/`). `#` lines in harness
  logs are notes; `check` and `report` skip them. `check` splits R lines into segments on each backward seq step
  (a stream restart or a reboot). A segment's phase is its first non-gap window; a non-gap window off that phase
  modulo the stride is misaligned and fails the check. `skipped` counts windows that printed nothing between
  consecutive R lines of a segment. A gap window is exempt and does not change the phase: it is the newest window
  that closed inside a hole, run on the next frame, so its seq is off the grid. On the timer path, with the ring
  drained, `check` rejects `lost` below `drop`: every offered frame has the next seq and frames keep coming, so the
  consumer has seen the frame after every hole. On the stream path that comparison is not applied, because the host
  decides the next seq and a drop just before the host stops, or just before a restart, leaves `lost` below `drop`
  with the ring empty. Every S line in the log is checked; the timer lower bound and the stream
  transport bound are final-line rules. `check --path auto` (the default) takes the path from the last V
  line: `clip=none` is a stream image, a clip CRC a timer image. With no V line (a capture started mid-run)
  or a V line from before `clip=` existed, only the rules of both paths run, and a log they find no error in
  ends with `CHECK INCOMPLETE` (exit 3), not `CHECK OK` (exit 0); `--path timer|stream` applies that path's
  rules. A failed rule, a `KWS E` line or a log without S lines is `CHECK FAILED` (exit 1).
- [x] Verify: `.venv/bin/pytest host/tests -q`; twister wire tests pass. Commit `h2: wire format and host tools`.

### Task 5: Model, features, INT8 quantisation, host accuracy check [host]

**Files:** Create `ml/pyproject.toml`, `ml/kws/{data,features,model,train,quantize,evaluate,clip,export}.py`,
`ml/tests/`, `lib/kwscore/include/kws/features.h`, `lib/kwscore/src/features.c` (MFCC; CMSIS-DSP FFT on target, a
reference FFT on host), `ml/csrc/` host build of `features.c` (shared library for the check), `app/model/` (generated
`model_data.c`, `labels.h`, model sha256), `app/audio/clip.bin` generation script (not the binary if > 1 MB),
`docs/results/model.md`, `docs/results/model/` (train.json, quant.json, eval.json, data-meta.json).

- [x] Download the dataset with checksum into `data/`; 12-class splits from the official lists; background-noise
  `_silence_` clips; unknown-word downsampling (record ratios).
- [x] Tests first: `test_features_shape_49x10`; `test_c_features_match_python` (C front end via ctypes vs numpy on 200
  test clips: max abs diff small, INT8-quantised features equal within ±1 LSB for ≥ 99 % of values);
  `test_quantized_model_ops` (only ops supported by TFLM CMSIS-NN and Neutron: CONV_2D, DEPTHWISE_CONV_2D,
  AVERAGE_POOL_2D, FULLY_CONNECTED, SOFTMAX, RESHAPE); `test_int8_io` (int8 input/output, scale/zero point exported).
- [x] Train DS-CNN-S (`flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m kws.train`), full-integer
  quantisation with a representative dataset, evaluate float / INT8 (Python features) / INT8 (C features) on the test
  list; confusion matrix; numbers into `docs/results/model.md` with the command and versions.
- [x] Known clip: 12 s, 16 kHz, from test-set utterances (keywords, unknown, silence, noise) at recorded offsets →
  `clip.bin` + `clip_timeline.csv` + `expected_results.csv` (host pipeline at 100 ms stride: per-window top label and
  INT8 score). Size checked against the `audio` partition.
- [x] Verify: accuracy targets met (or the shortfall written down and the plan adjusted); `bash scripts/ci.sh ml`
  (`flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m pytest -q tests`). Commit
  `h2: model, quantisation and host accuracy`.

### Task 6: Firmware pipeline with TFLM + CMSIS-NN; builds for frdm_mcxn947 and functional run on QEMU [host]

**Files:** Create `app/src/{producer_timer.c,consumer.cpp,infer_tflm.cpp,report.c,shell_cmds.c,clip.c}`,
`app/src/kws_app.h`, `app/boards/mps2_an521_cpu0.conf` (no overlay: with no `audio` partition the clip is embedded
in the image, `CONFIG_KWS_CLIP_EMBEDDED`),
`tests/app/` (twister pytest harness for the QEMU run), update `app/prj.conf`, `app/Kconfig` (`KWS_RING_SLOTS`,
`KWS_SKIP_BACKLOG`, `KWS_INJECT_DELAY_MS` default 0, `KWS_INPUT_TIMER|KWS_INPUT_STREAM`).

- [x] Timer producer: `k_timer` every 10 ms in ISR context copies the next 160 samples of the clip (loops) into a ring
  slot. Consumer thread: frame → feature column every 2 frames → `kws_sched_decide` at stride → TFLM invoke →
  result to the report msgq. Report thread prints `R`/`S` lines. Shell: `kws stats`, `kws reset`, `kws inject <ms>`,
  `kws features` (no argument: dump the next window's INT8 features; the report thread prints the line).
- [x] Tests first: QEMU (`mps2/an521/cpu0`, FPU + CMSIS-DSP) twister pytest test runs the app for ≥ 30 s of clip and
  checks: labels per window equal `expected_results.csv` (allowing a documented tolerance if QEMU timing skips
  windows — `skip` must then be counted), accounting invariant, `kws inject 200` produces skips and `gap`/`drop`
  counters consistent with the policy, recovery after `kws inject 0`. (Functional only, no timing numbers.)
- [x] Builds for `frdm_mcxn947/mcxn947/cpu0` with sysbuild + MCUboot; `rom_report`/`ram_report` saved to
  `docs/results/footprint.md` and checked against the memory layout table (image fits 768 K, RAM fits 320 K with
  ≥ 20 % headroom, arena size from TFLM `arena_used_bytes` on QEMU).
- [x] Commit `h2: firmware pipeline (TFLM + CMSIS-NN)`.
- As built: the consumer is C (`consumer.c`; only `infer_tflm.cpp` is C++). `mps2/an521/cpu0` has no FPU in
  Zephyr (CPU_HAS_FPU=n), so the QEMU run is soft-float with CMSIS-DSP and `CONFIG_QEMU_ICOUNT_SHIFT=3`. `kws features`
  dumps the next window run (no argument). The banner test moved from `qemu_cortex_m3` (the image no longer fits)
  to `mps2/an521/cpu0`. QEMU result: every window runs (skip=0) and 100 % of the clean windows match
  `expected_results.csv`, scores within the tolerance of 3 LSB that `tests/app/test_pipeline.py` asserts (on the board
  the largest difference is 2 LSB, `docs/results/m1.md`); gap windows are counted, not scored
  (`host/kwshost/compare.py`). Footprint: `docs/results/footprint.md`.

### Task 7: Reference builds: tflm_neutron, MCUboot sample, USB CDC ACM, and the stream input path [host]

**Files:** Create `scripts/build-refs.sh`, `app/src/producer_stream.c` (USB CDC ACM via `usbd`, fallback UART
`flexcomm4` at a configurable baud), `app/boards/frdm_mcxn947_mcxn947_cpu0_stream.conf`, `docs/results/footprint.md`
(append).

- [x] Build `external/zephyr/samples/boards/nxp/tflm_neutron` for `frdm_mcxn947/mcxn947/cpu0` (needs the blobs);
  `samples/sysbuild/with_mcuboot` (or `subsys/mgmt/mcumgr/smp_svr`) with sysbuild; `samples/subsys/usb/cdc_acm` with
  the new USB stack. Record sizes; check that model + Neutron runtime + MCUboot slots fit the layout (design risk 1).
- [x] Stream producer: CDC ACM RX → COBS decoder (`frame_wire.c`) → ring, using the same `struct kws_frame` and
  policies; a decode error or CRC failure is counted (`rx_bad`), never fed. Unit-tested decoder from Task 4; the app
  builds with `-DEXTRA_CONF_FILE=..._stream.conf`.
- [x] Commit `h2: reference builds and stream input path`.

As built:
- `scripts/build-refs.sh [neutron|mcuboot|cdc|all]`. Sizes and the design risk 1 verdict (about 500 K of 768 K,
  two thirds of the slot, with the sample's 95 K model as a stand-in; the layout stands) are in
  `docs/results/footprint.md`.
- The stream UART is a devicetree chosen node `kws,stream-uart`. Build targets in `scripts/build.sh`:
  `frdm-stream` (CDC ACM, `boards/*_stream_cdc.overlay` + `boards/*_stream.conf`), `frdm-stream-vcom`
  (LPUART4 at 921600 Bd, shell off, `stream_vcom.conf`) and `qemu-m33-stream` (an521 uart1 = host pty,
  `boards/mps2_an521_cpu0_stream.conf`: a 24 KB stream byte buffer instead of the 4 KB default, because QEMU has
  no line rate and delivers a host stall's backlog at once; the board images keep 4 KB).
  The two FRDM stream builds are build-only twister scenarios.
- Scheduler: the seq is the host's. A backward jump of more than one window is a stream restart (`restarts`, S
  field `rst`); a smaller backward step is `old` and discarded. The stride phase follows the first seq. So a
  second `kwshost send` from seq 0 is a restart only after a session of more than 100 frames; after a shorter one
  its first frames are `old` and the old stream continues from there (Interfaces, `sched.h`). `kwshost send` has
  no start seq, so a new stream after a short session needs a device reboot.
- S line gained `rx_bad rx_ovr old rst` and `dfirst`/`dlast` (first and newest dropped seq since boot or the last
  `kws reset`, 0 when `drop` is 0); `rx_bad`/`rx_ovr` are cumulative (`kws reset` keeps them).
- `tests/board/test_m1_input.py::test_stream_restart_and_garbage` sends the clip once (seq 0..1199), then
  garbage bytes and one frame (seq 5000) whose COBS body has a flipped byte, then 600 frames from a new sender
  at seq 0. It checks labels on the console lines of both sessions, read before the frames it adds for the final
  count (no mismatches, no seq errors, max score diff at most 3),
  that windows plus gap windows cover session 1 (windows 0..110) and session 2 (windows 0..50) minus `skip`,
  that `rx` equals the frames sent, the stream accounting rules, `rx_bad` at least 1, `rst` 1 and `old` 0.
  `bash scripts/ci.sh board-selftest` runs it on QEMU at 0.5x; the board runs it at 1x.
  `bash scripts/qemu-stream.sh` runs it alone.

### Task 8: Board test harness [host]

**Files:** Create `tests/board/conftest.py` (options `--port`, `--runner pyocd|linkserver`, `--build-dir`),
`tests/board/test_m0_boot.py`, `test_m1_input.py`, `test_m2_realtime.py`, `test_m3_upgrade.py`, `test_m4_cpu.py`,
`test_m4_npu.py`, `scripts/board-detect.sh`, `scripts/flash.sh`.

- [x] Harness flashes via `west flash -r <runner>`, opens the serial port, collects lines into
  `docs/results/<milestone>/<stamp>-<test>.log` (stamp = session start, UTC, `YYYY-MM-DDTHHMMSSZ`; `-2`, `-3` when
  the name is taken), and runs the `kwshost` checks. Tests skip with a clear reason when `lsusb -d 1fc9:` finds
  nothing.
- [x] Self-test without board: the harness runs against the QEMU build (serial over a pty) for `test_m0_boot` and the
  parsing paths. Commit `h2: board test harness`.

As built:
- `bash scripts/board-test.sh <name> [pytest args]` runs `tests/board` (log `build/logs/board-<name>.log`). Options:
  `--port auto` (MCU-Link VCOM by-id), `--runner pyocd|linkserver`, `--build-dir`, `--stream-build-dir`,
  `--stream-port auto` (CDC ACM by-id `*kws-firmware_stream*`), `--stream-transport cdc|vcom` (board path 2: CDC
  ACM, the default, or the MCU-Link VCOM fallback), `--stream-baud` (vcom: the stream image's console and stream rate,
  default 921600), `--npu-build-dir`, `--flash-clip` (the default:
  program the clip with the first flash of a session; `--no-flash-clip` skips it), `--no-flash`, `--duration`,
  `--qemu <build dir>`, `--attach` (board: no flash and no reset; only the power-cycle check runs). The board's
  console logs go to `docs/results/<mN>/<stamp>-<test>.log` (stamp = session start, UTC, `YYYY-MM-DDTHHMMSSZ`;
  `-2`, `-3` when the name is taken). A board boot (flash, or reset only) reads from the first boot-start line that
  arrives after its own reset began: what the console queued before (`during flash:`), and every line up to that
  boot-start line (`before reset:`), is logged as a note. After a flash the harness first waits for the runner's
  boot to print its V line: a boot still printing its banner, or one that starts within 1 s of flash.sh returning
  (`LATE_BOOT_S`). So it reads only the boot its own reset started as long as the runner's boot starts within that
  second (on the board it has always started before flash.sh returns) and no other boot starts during the reset.
- `scripts/flash.sh [-r runner] [--clip] <dir> | --clip-only [dir] | --reset`. The clip goes to the audio partition
  at the address in that build's zephyr.dts (`--clip-only` defaults to `build/app-frdm-mcuboot`), with
  pyocd/LinkServer, because `west flash` does not program it. Fails fast with no probe.
- `scripts/board-detect.sh`: exit 0 ready, 2 absent, 3 blocked. When blocked it prints the udev rule if a USB node
  of the FRDM-MCXN947 MCU-Link is not accessible, and the stream port's rule (`2fe3:0004`) if the USB CDC ACM port
  is present but not accessible; for other causes it names the cause: USB enumeration failed, `pyocd list`
  failed or timed out, the probe is not ready or reported an error, or the selected VCOM belongs to another MCU-Link
  or cannot be matched to the probe. The pyocd MCXN947 pack (NXP.MCXN947_DFP 26.09.00) is installed.
- Tests: m0 banner/first results/reset, power-cycle check (`--attach`); m1 timer path, stream path, restart and
  garbage, alignment, timestamps after an idle, 2x stress; m2 timing + labels, features vs
  `app/audio/expected_features.csv` (new: `ml/kws/ref_features.py`, all 120 windows), a `kws features` dump within
  the deadline, slow consumer at 50/120/250 ms, `kws stats`/`kws reset` and the dropped-seq range under overload,
  peak RAM (every stack's watermark from the kernel shell's `kernel thread stacks`, the arena in use);
  m3 self-test verdict (QEMU and board) and upgrade/revert (board only, Task 12); m4 CPU busy time and per-stage
  timing on the default image (`test_m4_cpu.py`), and the NPU comparison only with `--npu-build-dir`
  (`test_m4_npu.py`).
- Self-test: `bash scripts/ci.sh board-selftest` runs every test that QEMU can run; it skips only the tests marked
  `board_only` and, unless `KWS_SELFTEST_SLOW=1`, the idle-wrap timestamp test. On QEMU the
  device features must equal the host's within 1 LSB (`FEATURE_TOL`), and at inject 50/120/250 ms the test checks
  the policy: an overload skips or drops, a delay that is not an overload drops nothing, and the backlog drains. (On
  the board 50 and 120 ms gave skips only and 250 ms ring drops, `docs/results/m2.md`.) QEMU streams at 0.5x: at 1x the
  emulated per-byte UART interrupts run out of host CPU (bytes overflow). QEMU's pty backend polls about once a second
  for a reader and does not read the stream pty until the host side has opened it, so the harness opens the stream pty
  when QEMU boots, keeps it open, and waits 1.5 s before the first write (`QemuTarget.wait_stream_connected`); otherwise
  a second of frames arrives at once.
- The VCOM fallback stream shares the console tty: with `--stream-transport vcom` the m1 stream tests write the
  frames through the console port of the `frdm-stream-vcom` image (no shell, so no shell commands; the final S line
  comes from the periodic ones, `docs/results/m1.md`). By hand: `python -m kwshost send --port <console tty> --baud
  921600 --clip app/audio/clip.bin`.
- Results parser: KWS lines may follow the shell prompt on the same console line.

---

## Board milestones (in order; stop at WAITING-BOARD / BLOCKED as the run instructions say)

### Task 9: Milestone 0 on the board [board]

- [x] Detect (`lsusb -d 1fc9:`), find the MCU-Link VCOM tty, check pyocd sees the probe (`pyocd list`; install the
  MCXN947 pack with `pyocd pack install mcxn947`); if permissions fail → `STATE: BLOCKED` with the udev rule.
- [x] Flash hello_world; then tflm_neutron sample (record its output and inference time); MCUboot sample.
- [x] Flash MCUboot + app (signed) + `audio` partition once; then **cold boot without the host loading anything**
  (power-cycle via `pyocd reset` is not enough: also ask the probe to reset with no flash and read the banner; record
  that the banner reports the expected version). Note whether a true unplug was done (done by hand). Ticked for
  the start from flash after probe resets; the start after a physical power cycle is the next box.
- [x] Cold start after a physical power cycle (unplug and replug by hand, then `board-test.sh m0-power -m m0
  --attach`). The signed M0 recovery image passed on 2026-12-05.
- [ ] USB CDC ACM: does the board enumerate as CDC ACM with `usbd`? Measure host→board throughput with
  `kwshost throughput`; if < 64,000 B/s or not working, test MCU-Link VCOM at increasing baud and record the result.
- [x] Write `docs/results/m0.md` (conclusions, layout as flashed). Commit `h2: milestone 0 on board`.

As run (details and logs in `docs/results/m0.md`):
- The tflm_neutron sample prints no time: `scripts/invoke_cycles.py` reads the DWT cycle counter at the entry and
  return of `MicroInterpreter::Invoke()` through the debugger (5.62 ms on the NPU at 150 MHz).
- The reset checks passed. After the 2026-12-03 replug the check found the M3 upgrade image and failed.
  After both USB cables were disconnected and power restored on 2026-12-05, the attach-only check found the
  signed M0 recovery image in confirmed slot 0. Frame timing put startup within one second of VCOM enumeration.
  [Cold-start measurements and logs](results/m0.md#physical-cold-start)
- CDC ACM box open: the high-speed USB1 connector was not cabled until 2026-12-03; since then the `frdm-stream`
  image enumerates as CDC ACM, and a throughput run waits for a udev rule that gives the host user access.
  The VCOM fallback carries 91,451 B/s at 921600 Bd with no loss, and up to 193,857 B/s at 2,000,000 Bd; 3,000,000 Bd
  overflows the firmware's byte ring. With the M0 firmware the inference thread did not run while bytes arrived at
  line rate; fixed in M1 (the stream ISR wakes the decoder thread only on a frame delimiter or a half-full byte ring,
  `docs/results/m1.md`).
- An erased audio partition does not fault the timer image: its banner says `clip=d1ee8a12` (CRC-32 of 0xFF bytes).

### Task 10: Milestone 1 — both input paths with accounting [board]

- [x] Path 1 (timer + flash clip) for 10 min; path 2 (host stream at 100 frames/s) for 10 min; both report `S`
  lines every second; `kwshost check` verifies window alignment (per segment, gap windows exempt, a restart starts
  a new segment) and `rx == proc + drop + level`; ring HWM recorded. On the timer path a drained ring must have
  `lost` at least `drop`, since every offered frame has the next seq and frames keep coming. On the stream path
  `lost` may stay below `drop` at level 0: the host decides the next seq, so a drop just before the host stops, or
  just before a restart, is not a sequence hole. Every S line is checked, not only the final `kws stats`
  reply; the timer lower bound and the stream transport bound are final-line rules.
- [x] Stress path 2 at 2× rate briefly to show where loss happens (transport vs ring), counted on both sides.
- [x] `docs/results/m1.md`. Commit `h2: milestone 1 input paths`.

As run (details and logs in `docs/results/m1.md`):
- Path 2 went over the MCU-Link VCOM at 921600 Bd (`frdm-stream-vcom`, no shell), because the USB1 connector for CDC
  ACM was not cabled then: `board-test.sh m1 -m m1 --stream-transport vcom`. With no `kws stats`, the harness takes the
  final S line from the periodic ones (it continues the stream with exactly the frames that bring the next one).
  Path 2 over CDC ACM, the default transport, is still to run: USB1 is cabled since 2026-12-03, and the run waits for
  the udev rule that lets the host user open the port (`docs/review/h2.md`, remaining board work).
- The first harness run failed path 2: the stream UART ISR woke the decoder thread for every byte, which on the VCOM's
  LPUART (one interrupt per byte) took most of the CPU (1x: 1,614 deadline misses, 8 ring drops, 864 report lines
  lost in 10 min). The ISR now wakes it on a frame delimiter or a half-full byte ring; after that 1x had no drop, no
  skip, at most two misses in 6,000 windows (both after one stall on the host side of the VCOM link) and ring HWM 8
  to 15 over three sessions (timer path: HWM 5).
- 2x: no transport loss, no ring drop, 87 windows skipped by the scheduler, and no result lost. Before, the
  report queue lost 82 lines at 2x: the report thread, below an inference thread that always has work at 2x, did not
  run until the stream stopped. A post that finds the queue full now waits for a slot (`KWS_REPORT_WAIT_MS`), so
  overload stays within the two written levels, and the 2x test requires `rep_lost 0` like the 1x tests.

### Task 11: Milestone 2 — real-time firmware measurements [board]

- [x] Fixed model, clip, clock (record `SystemCoreClock`): pure inference time (cycle counter around `Invoke`, N ≥
  1000), last-frame-to-result latency P50/P99/max, deadline miss ratio, peak RAM (static + TFLM arena + stack
  watermarks), on-board labels vs `expected_results.csv`, on-board features vs host features (`kws features`).
- [x] Slow consumer: `kws inject` 50/120/250 ms for 30 s each → verify drops/skips follow the written policy; measure
  the time from `inject 0` until backlog ≤ 1 stride and no more misses. `test_slow_consumer` notes it as
  `recovery_ms=<device ms> host_recovery_s=<host s>` for `docs/results/m2.md`. The two are different intervals, not
  one interval on two clocks:
  - `recovery_ms` (device µs, R lines): from the `t_res` of the first R line after `inject 0` whose `inf_us` is back
    within the pre-inject p50 + 20 % (the first window run without the injected delay) to the `t_res` of the first
    R line from which 10 R lines in a row have `miss=0`. `miss=0` is a result within the 100 ms deadline (one
    stride) of its window's last frame, so at most one stride of frames was queued behind that window; the ten
    windows stand for "no more misses". Latency still above the pre-inject level does not count.
  - `host_recovery_s` (host clock): from sending `kws inject 0` to the arrival of the first S line with `lvl` ≤ one
    stride and no new miss or drop since the S line before it (more frames received in between than that S line
    shows queued). It starts before the injected delay has ended, and it ends only once a whole interval between
    two S lines has had no miss.
- [x] `docs/results/m2.md` + one-page design trade-offs draft. Commit `h2: milestone 2 real-time measurements`.
- [x] The on-board debugging episode is *not* done here (Task 14).

As run (details and logs in `docs/results/m2.md`; firmware `3cc1d38`, `SystemCoreClock` 150 MHz):
- 1,000 windows: `inf_us` median 57,806 µs (57,779–57,814), last frame to result P50 58,449 / P99 58,459 / max
  58,459 µs, no miss, all 1,000 labels match; `Invoke` alone by the DWT counter: 8,666,180 cycles (57,774.5 µs),
  50 runs within 8 cycles. Device features equal the host's (max difference 0).
- Peak RAM: 82,888 B static (link map), arena 23,028 of 32,768 B in use, stack watermarks read with the kernel
  shell's `kernel thread stacks` (smallest margin: the shell's, 968 B unused); at most 64,340 B (62.8 K) ever
  written.
- Slow consumer 50/120/250 ms: skips only at 50 and 120 ms, ring drops at 250 ms, `lost == drop` once drained,
  `rep_lost 0`; `recovery_ms` 0.0 / 0.0 / 120.8 ms. The skip rule needs `KWS_SKIP_BACKLOG` below
  `KWS_RING_SLOTS - 1` (an 8-slot ring recovered in 1.1–1.3 s); the build now checks it.

### Task 12: Milestone 3 — upgrade and recovery [board]

- [x] mcumgr SMP over the CDC ACM or UART transport: upload a v+1 image to `image-1`, `image test`, reset; the image
  runs the known clip, compares labels, and calls `boot_write_img_confirmed()` only on success.
- [x] Bad image: correctly signed, boots, but `CONFIG_KWS_SELFTEST_FAULT=y` corrupts the label mapping → self-test
  fails → no confirm → reset → back on the old version (banner shows it).
- [x] Record per reboot: version, slot, recovery time. Reset during upgrade via the debugger; power-loss recovery
  needs a switchable hub or a manual unplug: if neither, write the steps and mark that row `pending manual`.
- [x] `docs/results/m3.md`. Commit `h2: milestone 3 upgrade and recovery`.

As built:
- Self-test verdict in `lib/kwscore` (`kws/selftest.h`, ztest `kws.core.selftest`); app glue `app/src/selftest.c`
  in the report thread: first 30 counted windows (non-gap results, and failed inferences as mismatches) vs `expected_top.inc` (generated from `app/audio/expected_results.csv`),
  max 2 mismatches; prints `KWS U st=pass|fail ... act=confirmed|confirm_failed|reboot|unconfirmed|none` (the
  Interfaces U line); `kws selftest` re-prints it.
  On an unconfirmed MCUboot image, pass calls `boot_write_img_confirmed()` and fail reboots (`KWS_SELFTEST_REBOOT`).
- SMP over the shell transport on the VCOM (`app/mcuboot.conf`: IMG and OS groups); host side `scripts/smp.sh`
  (`smp_upload.py` for image transfer, smpmgr 0.20.2 for state and reset). Upgrade marks the signed image
  for test, checks its pending state and resets. `smp.sh upload`, `test` and `erase` run those steps alone (the
  interrupted-upgrade tests).
- Images: `scripts/build.sh frdm-mcuboot` (0.1.0), `frdm-mcuboot-next` (0.1.1, `app/upgrade/VERSION.next`),
  `frdm-mcuboot-fault` (0.1.2 + `CONFIG_KWS_SELFTEST_FAULT`). The version reaches the signature and the banner
  through `KWS_VERSION_FILE` (environment, because sysbuild does not forward `app_*` CMake variables).
- QEMU: twister `kws.app.selftest_pass` / `kws.app.selftest_fault` pass; the board test `test_selftest_verdict` passes
  on QEMU; `test_upgrade_and_revert` (upload 0.1.1 → confirm → reset survives → upload 0.1.2 → fail → revert),
  `test_flash_erase_keeps_inference_speed`, `test_reset_during_upload` and `test_reset_during_swap` are board-only.
- Reboot times are recorded by the harness. `test_upgrade_and_revert` notes
  `reboot <label>: banner_s=<host s> verdict_s=<host s>` for the SMP upgrade reset, the plain reset, the reboot of
  the faulty image and the revert (host time from smpmgr returning, from the start of the probe reset call, or from
  the failing verdict, to the V line and to the U verdict). `<=` instead of `=` marks an upper bound: a line that
  came after a `kws version` / `kws selftest` request (the boot banner or the verdict may have printed before the
  console was reopened), and both times of the plain reset, whose start includes starting pyocd and connecting to
  the probe. That row also notes `reset_call_s=<host s>`, the length of the reset call: minus it, the times are
  lower bounds.

As run (details and logs in `docs/results/m3.md`; checkout `de558c5`, the three images built from it; `de558c5` is a
work-branch commit, `dce5e72` on main, whose firmware differs from it only in two comments):
- `bash scripts/board-test.sh m3 -m m3`: 5 of 5 passed in one session (2026-12-03). 0.1.1 booted in test mode,
  passed the self-test and confirmed itself, and stayed confirmed after a probe reset; the faulty 0.1.2 failed its
  self-test (`act=reboot`) and MCUboot went back to 0.1.1, confirmed. Recovery times per reboot are in the results.
- Reset during an upgrade, through the probe, twice: half way through the SMP upload (the old image boots unchanged,
  a complete upgrade afterwards works) and inside the MCUboot swap (MCUboot resumes the swap, the new image
  confirms itself). Inference time is unchanged after the swap, the confirm, the revert and a slot erase.
- Power loss during an upgrade: no switchable hub, so that row is `pending manual`; the steps are in the results.
  An unplanned power cut on 2026-12-03, with no upgrade under way, left the confirmed 0.1.1 booting as before.
- Earlier sessions (2026-12-02, and 2026-12-03 on the checkout before the rebase) are listed in the results,
  failures included.

### Task 13: Milestone 4 — CPU vs Neutron NPU [board]

- [ ] Convert the INT8 model with `neutron-converter` (eIQ Toolkit, NXP download; if not available on the server →
  note it in STATUS.md and continue with what is possible); build the NPU variant (`CONFIG_TFLM_NXP_NEUTRON=y`).
- [ ] Same clip on CPU and NPU: output agreement, end-to-end latency, CPU busy time (idle-thread cycle counter),
  per-stage timing (features, invoke, report). `docs/results/m4.md`. Commit `h2: milestone 4 NPU comparison`.

As built before the board: there is no NPU build of the app. `neutron-converter` is not installed on the build host
(a download behind an NXP login), so there is no converted model; `scripts/build.sh` has no NPU target, and
`tests/board/test_m4_npu.py` skips without `--npu-build-dir`. The only Neutron build is the upstream
`tflm_neutron` sample (`scripts/build-refs.sh neutron`, Task 7). Without the converter, M4 is the CPU side only:
end-to-end latency, CPU busy time and per-stage timing from the S line (`t_up`, `t_busy`, `t_fe`, `t_inf`, `t_rep`,
see Interfaces), with the NPU rows of `docs/results/m4.md` marked not measured.

As run (details and logs in `docs/results/m4.md`; checkout `9ef9c69`, `frdm-mcuboot`, timer input, 150 MHz): the CPU
side only. Neither box is ticked: `neutron-converter` was still not on the build host, so there is no converted model,
no NPU build and no comparison; `test_m4_npu` skipped.
- `bash scripts/board-test.sh m4 -m m4`: `test_cpu_stage_timing` passed in each of three sessions (two on `9ef9c69`, one
  earlier on `e8cd4b5`). Over 200 windows after 20 warm-up results: CPU busy 70.96 %; per window, inference 57,799.9 µs,
  report printing 10,600.3 µs (0.968 of the UART line time at 115200 Bd), front end 2,448.3 µs, rest 111.3 µs. Last
  frame to result P50 58,450 / P99 58,461 / max 58,461 µs, no miss, 200 of 200 labels match.
- Against the same 200 windows of M2's run (`3cc1d38`): `e8cd4b5` gives the same R lines and stage times except the
  report thread's; `9ef9c69`, which adds the flash-cache restore, has the front end 39.1 µs per window lower and the
  last frame to result 1 to 4 µs higher per window. The cause of each difference is not broken down.

### Task 14: User debugging episode preparation and review page [host, last]

- [x] [Debugging guide](review/debug-episode-guide.md) covers how to reproduce an overload sequence gap with the same clip (commands),
  what instrumentation exists (counters, first/last dropped seq, timestamps, `kws stats`, ring head/tail symbols to
  watch, breakpoints and watchpoints to set with pyocd gdbserver / LinkServer + `west debug`), how to decide receive vs
  queue vs inference, and how to rerun the same audio after a fix and compare accounting.
- [x] `docs/review/h2.md` (one page): what works, numbers, what is reused vs ours, open items.
- [x] `STATE: WAITING-USER`. Commit `h2: debug episode guide and review page`.

As run: the guide's board commands were run on the FRDM-MCXN947, except the CDC stream versions (no udev rule for
the CDC port) and the LinkServer ones (not installed); the guide says which, with the board logs in
`docs/results/debug-guide/`. `docs/review/h2.md` links the board results and lists the open board items. The
debugging episode itself is done by hand, outside this task.
