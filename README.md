# kws-firmware

Continuous keyword spotting firmware for the NXP FRDM-MCXN947 (Cortex-M33, Zephyr). 10 ms audio frames, replayed by
a timer from a clip in flash or streamed from a host over USB CDC ACM or the debug UART, go through a fixed-slot
ring into an MFCC front end; every 100 ms an INT8 DS-CNN (TFLM + CMSIS-NN) runs on the newest 1 s window or the
window is skipped by a written overload policy. Every frame is accounted for, and an MCUboot upgrade is confirmed
only after the new image passes an inference self-test.

State: everything here builds, and runs on QEMU (`mps2/an521/cpu0`) and the host; the FRDM-MCXN947 images build.
The on-board milestones (`docs/plan.md` Tasks 9–13) are in progress; a milestone's board results go to
`docs/results/m<N>.md` once it has run on the board. There is no NPU build (see below). `STATUS.md` has the current
state.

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
- **Upgrade self-test**: a test image confirms itself only when the labels of its first 30 windows of the known clip
  match the expected ones (at most 2 mismatches); a failing image reboots and MCUboot reverts (`kws/selftest.h`,
  `app/src/selftest.c`).
- **One sequenced wire format** (COBS + CRC-16) for the stream path, mirrored in C and Python and pinned by the
  same golden vectors (`kws/frame_wire.h`, `host/kwshost/frame.py`).
- **Model and front end**: the MFCC front end in C (`lib/kwscore/src/features.c`), checked against the Python one;
  the DS-CNN-S model trained and quantised here (`ml/`, `docs/results/model.md`).
- **Test tooling**: host tools (`host/kwshost/`: sender, checks, reports) and the board harness (`tests/board/`),
  which also runs against QEMU (`scripts/ci.sh board-selftest`).

The decisions behind these are in `docs/plan.md` ("Design decisions" and "Interfaces").

## Reused

- Zephyr v4.5.0 (kernel, drivers, shell, the `usbd` USB device stack, mcumgr/SMP), MCUboot through sysbuild,
  TensorFlow Lite Micro with CMSIS-NN kernels, CMSIS-DSP for the FFT, NXP `hal_nxp`. Versions and commits:
  `docs/versions.md`.
- The DS-CNN-S architecture (MLPerf Tiny keyword spotting) and the Google Speech Commands v0.02 dataset; training and
  INT8 conversion with TensorFlow and LiteRT.
- Upstream samples (`tflm_neutron`, MCUboot, CDC ACM), built only as references to size the memory layout
  (`scripts/build-refs.sh`); they are not part of the firmware.

## NPU

The CPU vs Neutron NPU comparison (Task 13) needs the model converted with NXP's `neutron-converter` (eIQ Toolkit,
a download behind an NXP login), which is not installed here. There is no NPU build of the firmware yet; until there
is, milestone 4 covers the CPU side only: CPU busy time and per-stage timing from the stats line.

## Build and test

```
bash scripts/setup-tools.sh          # once: west workspace, Zephyr SDK, host Python environment
bash scripts/ci.sh fast              # host tests + lib/kwscore ztests on QEMU
bash scripts/ci.sh all               # every twister scenario (the app on QEMU too), host and ML tests, board harness on QEMU
bash scripts/build.sh <target>       # targets listed at the top of scripts/build.sh
bash scripts/board-test.sh <name> [pytest args]  # board milestones (docs/plan.md Task 8)
```

Plan, interfaces and device output lines: `docs/plan.md`. Results: `docs/results/`.
