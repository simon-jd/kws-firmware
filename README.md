# kws-firmware

Continuous keyword spotting firmware for the NXP FRDM-MCXN947 (Cortex-M33, Zephyr). 10 ms audio frames, replayed by
a timer from a clip in flash or streamed from a host over USB CDC ACM or the debug UART, go through a fixed-slot
ring into an MFCC front end. Every 100 ms an INT8 DS-CNN (TFLM + CMSIS-NN) runs on the newest 1 s window unless
the scheduler skips it to clear a backlog. When missing input frames span several 100 ms boundaries, only the newest
window can still run; the older ones are counted as skipped too.

This project implements the frame ring and its overload accounting, the window scheduler, the stream wire format,
the upgrade self-test, the MFCC front end and the trained INT8 model. It reuses Zephyr (kernel, drivers, USB stack,
shell, mcumgr), MCUboot, TensorFlow Lite Micro with CMSIS-NN, CMSIS-DSP for the front end's FFT, NXP `hal_nxp` and
the MLPerf Tiny DS-CNN-S architecture. [Designed here](#designed-here) · [Reused](#reused)

## On the FRDM-MCXN947

- **M0 · Boot from flash.** After programming, two probe resets brought back the signed KWS image in slot 0
  without another download. After both USB cables were unplugged and power was restored on 2026-12-05, the attach-only check confirmed the signed recovery image booted from flash. [Boot logs and procedure](docs/results/m0.md)
- **M1 · Continuous input.** In separate 10-minute runs, timer replay from flash and real-time streaming over
  the MCU-Link virtual serial port (VCOM) both recorded zero ring drops and zero skipped windows. The timer run met
  every deadline and the VCOM run missed two. In a third 10-minute run, USB1 CDC delivered all 60,000 frames. The consumer processed every frame, with zero skipped windows or missed deadlines. [Input tests and logs](docs/results/m1.md)
- **M2 · CPU inference and overload.** Across 1,000 timer-fed windows at 150 MHz, median inference took 57.806 ms.
  All 1,000 results met the 100 ms deadline measured from the last frame. In a separate run, adding 250 ms per
  inference filled the ring. The first two windows without the added delay (325 and 326) still missed the deadline.
  Starting with window 327, every remaining result in the log met it. The final sequence-gap count matched all 424
  dropped frames. [Timing and overload tests](docs/results/m2.md)
- **M3 · Upgrade and recovery.** Over SMP on the VCOM, a new signed image confirmed itself after its known-clip
  self-test, and a deliberately faulty image failed it and MCUboot went back to the previous version. A probe reset
  in the middle of an upload and another in the middle of an MCUboot swap each left a working, correct image. Each
  uninterrupted swap took about 7.75 s. Power loss during an upgrade still needs a board operator. [Upgrade logs
  and reboot times](docs/results/m3.md)

[Board status](STATUS.md) · [Results and remaining board work](docs/review/h2.md)

The hands-on debugging exercise is pending. Its guide shows how to locate the first missing frame and replay the
same clip to compare the counters after a fix. On the USB1 stream image, both pyOCD methods connected to CPU0.
After each detach, eight frames sent over USB1 appeared in the VCOM counters. The guide lists the LinkServer
commands and individual probes that remain untried.
[Debugging guide](docs/review/debug-episode-guide.md)

## Designed here

- **Frame ownership**: a static pool of 32 frame slots (`lib/kwscore/include/kws/ring.h`). One producer (the timer
  ISR, or the stream thread) and one consumer; a slot belongs to one side or to nobody, and the producer never
  reclaims a slot the consumer may hold.
- **Overload policy, both levels counted**: a full ring drops the incoming frame (drop-newest, first and last
  dropped seq recorded); a backlog above one stride skips the window, with at most one inference in flight. Missing
  frames are filled with silence so windows stay time-aligned, and the results that cover them carry `gap=1`
  (`kws/sched.h`).
- **Accounting**: received, processed, dropped, ring level and high-water mark, lost seqs, windows run, skipped and
  past their 100 ms deadline. `rx == proc + drop + lvl` is checked on every stats line, with the bounds each input
  path allows (`host/kwshost/seqcheck.py`).
- **Upgrade self-test**: a test image requests confirmation after checking 30 gap-free windows of the known clip
  with at most 2 label mismatches. On failure it leaves the image unconfirmed and requests a reboot for MCUboot
  to revert it (`kws/selftest.h`, `app/src/selftest.c`).
- **One sequenced wire format** (COBS + CRC-16) for the stream path, mirrored in C and Python and pinned by the
  same golden vectors (`kws/frame_wire.h`, `host/kwshost/frame.py`).
- **Model and front end**: the MFCC front end in C (`lib/kwscore/src/features.c`), checked against the Python one;
  the DS-CNN-S model trained and quantised here (`ml/`, `docs/results/model.md`).
- **Test tooling**: host tools (`host/kwshost/`: sender, checks, reports) and the board harness (`tests/board/`),
  which also runs against QEMU (`scripts/ci.sh board-selftest`).

The design decisions, interfaces and device output formats are in the [firmware plan](docs/plan.md).

## Reused

- Zephyr v4.5.0 (kernel, drivers, shell, the `usbd` USB device stack, mcumgr/SMP), MCUboot through sysbuild,
  TensorFlow Lite Micro with CMSIS-NN kernels, CMSIS-DSP for the FFT, NXP `hal_nxp`. Versions and commits:
  `docs/versions.md`.
- The DS-CNN-S architecture (MLPerf Tiny keyword spotting) and the Google Speech Commands v0.02 dataset; training and
  INT8 conversion with TensorFlow and LiteRT.
- `scripts/build-refs.sh` builds the upstream samples separately. On the board, MCUboot started its signed sample
  app, the Neutron sample classified its own test image as `ship`, and the CDC ACM sample waited for a host
  connection. [Sample runs](docs/results/m0.md)

## NPU

On the board, M4 measured the CPU side over 200 timer-fed windows of a clean `9ef9c69` build: the CPU was busy
70.96 % of the time, and each 100 ms window spent 57.8 ms in inference, 10.6 ms printing the result line and 2.4 ms
in the front end. No deadline was missed. [CPU busy time and stage timing](docs/results/m4.md)

On the same clip and weights, the signed Neutron build agreed with CMSIS-NN on 195 of 200 aligned windows.
Median last-frame-to-result latency was 4.625 ms on Neutron and 58.449 ms on CPU. CPU busy time fell
from 70.96% to 17.15%. [Paired board measurements and differing labels](docs/results/m4.md#paired-cpu-and-neutron-run)

## Build and test

On an x86-64 Linux host with git, curl, uv, CMake and Ninja, `scripts/setup-tools.sh` installs the rest without
sudo, at the versions in `docs/versions.md`.

```bash
bash scripts/setup-tools.sh          # once: west workspace, Zephyr SDK, host Python environment
bash scripts/ci.sh fast              # host tests + lib/kwscore ztests on QEMU
bash scripts/ci.sh all               # every twister scenario (the app on QEMU too), host and ML tests, board harness on QEMU
bash scripts/build.sh qemu-m33       # build the application for mps2/an521/cpu0
```

To check the recorded M1 VCOM run on the host, include the 90 frames sent after the initial 60,000 to obtain the
final counter reading. The checker reports `transport_loss=0` and `CHECK OK`.

```bash
(cd host && ../.venv/bin/python -m kwshost check \
  --log ../docs/results/m1/2026-12-02T162744Z-test_stream_path.log --sent 60090)
```

For a board run, choose the image for the input path. Each milestone page gives the build and
`scripts/board-test.sh` commands used to collect its logs. [Build targets](scripts/build.sh) ·
[Signed boot](docs/results/m0.md) · [Timer and VCOM](docs/results/m1.md) · [CPU measurements](docs/results/m2.md)

[Host FFT profiling, paired replay and label audit](PERF_REPORT.md)
