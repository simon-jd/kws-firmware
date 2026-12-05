# Footprint

## Task 6: app on `frdm_mcxn947/mcxn947/cpu0`, sysbuild + MCUboot

Build: `bash scripts/build.sh frdm-mcuboot` (Zephyr v4.5, zephyr/gnu, `-Os`, CONFIG_ASSERT=y, shell on, mcumgr/SMP,
TFLM with CMSIS-NN kernels, CMSIS-DSP FFT, hard-float: `CONFIG_FPU=y`, `CONFIG_FP_HARDABI=y`, `CONFIG_CMSIS_DSP=y`,
`CONFIG_TENSORFLOW_LITE_MICRO_CMSIS_NN_KERNELS=y` in the app's `.config`). Reports: `bash scripts/footprint.sh` then
`python scripts/footprint_summary.py` (rom_report / ram_report of `build/app-frdm-mcuboot/app`); sizes from the
linker's memory-region summary in `build/logs/build-frdm-mcuboot.log`.
Measured 2026-12-02 at the end of the refactor, firmware 0.1.0 built from commit `6fc098b` (banner
`git=6fc098b01301`, the tree of `h2: refactor summary`), from a pristine build in a fresh git worktree. The
`rom_report` and `ram_report` trees, the linker memory-region summaries and the image sizes of that build are in
[`footprint/`](footprint/) (`6fc098b-*.log`, absolute paths replaced; see its README); the whole build logs stay in
the build host's evidence archive. `host/tests/test_footprint_doc.py` checks the current measured figures on this
page against those files and the committed logs and pages it cites. It does not check the layout and budget values,
which are not measurements, or the superseded figures of the stale build quoted below. The committed
`docs/results/m2/2026-12-02T182005Z-footprint.log` (firmware `3cc1d38`, the image measured in M2, built the same
way, in a different checkout path) repeats the top-level figures: the same RAM total and ram_report top level, the
same module totals, and an image 12 B smaller (linker FLASH 355,984 B, rom_report 355,972 B; the 12 B are in the
hidden part). The image size also moves by a few bytes with the checkout path: the same commit `3cc1d38` built in a
third path links to 356,000 B (`docs/results/m2.md`), so a difference of this size does not by itself show a firmware
change. The previous
numbers here (app 197,808 B) came from a stale build directory that had been configured without the board conf: no
FPU, no CMSIS-DSP, no CMSIS-NN kernels (refactor review F02, F03). They are replaced.
The known clip lives in the `audio` partition on this board, so it is **not** part of the image.

### Against the memory layout (docs/plan.md)

| Item | Measured | Budget | Verdict |
|---|---:|---:|---|
| App image (`zephyr.bin`) | 355,996 B (347.7 K) | `image-0` 768 K (769,898 B usable after header/trailer: the linker's FLASH region) | fits, 46.2 % used |
| Signed app (`zephyr.signed.bin`) | 356,148 B | 768 K | fits |
| MCUboot (`zephyr.bin`) | 51,524 B (50.3 K) | `mcuboot` 80 K | fits, 62.9 % used |
| Clip | 384,000 B | `audio` 432 K | fits (flashed once, separately) |
| App RAM (static) | 82,888 B (80.9 K) | 320 K | 25.3 % used, **74.7 % headroom** (≥ 20 % required) |
| TFLM arena | 23,028 B used of 32,768 B configured | ≤ 64 K | 70 % of the configured arena |

The arena use is TFLM `arena_used_bytes()` printed in the `S` line (`ram_arena=`): 23,028 B on
the board in every device `S` line of the measured M0 and M1 boots. The December 5 CDC capture also
quotes the preceding NPU image during programming (18,884 B), before the stream image booted. [CDC flash and measured boot](m0/2026-12-05T051943Z-cdc-console.log). The peak RAM is measured in Task 11. `KWS_ARENA_SIZE` stays 32 K
(≈ 9.5 K margin for kernel scratch differences).

### ROM breakdown (355,984 B in rom_report)

| Part | Bytes |
|---|---:|
| Model flatbuffer (`kws_model_data`) | 47,800 |
| TFLM runtime + kernels (`tflite-micro`) | 30,554 |
| CMSIS-DSP (78,936 B of it is `arm_common_tables.c`) | 83,340 |
| CMSIS-NN | 57,610 |
| Other modules: hal_nxp 8,190, zcbor 2,166, MCUboot 886 (bootutil 878) | 11,242 |
| App code (excl. model) | 4,474 |
| `lib/kwscore` (ring, sched, features + tables, self-test) | 7,512 |
| Zephyr: shell 17.5 K, drivers 14.3 K, kernel 11.7 K, mcumgr 6.2 K, lib 4.5 K, arch 4.1 K, other 6.0 K | 65,974 |
| Hidden / no paths (libc, libgcc, vectors, rodata without debug paths) | 45,404 |
| Generated (`OUTPUT_DIR`) | 1,978 |
| SDK glue (`.tools`) | 96 |

### RAM breakdown (82,413 B in ram_report)

| Part | Bytes |
|---|---:|
| TFLM arena (`arena`, static) | 32,768 |
| Frame ring `slots` (32 × 332 B) | 10,624 |
| Feature extractor state `fe` (+ CMSIS-DSP RFFT) | 5,168 |
| Feature ring `fring` (49 × 10 floats) | 1,960 |
| Consumer (`kws_infer`) stack 4,096 + thread 288 | 4,384 |
| Report thread: stack 2,048, 32-message queue buffer 3,840, feature-dump copy 490, thread 288, queue object and counters | 6,730 |
| Rest of the app (frame queue, TFLM interpreter and resolver, counters) | 1,253 |
| Main stack | 4,096 |
| Zephyr kernel rest (interrupt stack 2,048, system workqueue 1,344 = 1,024 B stack + 320 B object, idle and main threads) | 4,726 |
| Shell (UART backend, its 2,048 B stack, history) | 4,397 |
| mcumgr (SMP work queue stack 2,048, buffers) | 4,820 |
| Drivers and the rest | 1,487 |

Budget check against plan.md: ring 10.4 K (≈ 10.4 K planned), feature ring ≈ 2 K, arena 32 K (≤ 64 K), stacks
17.3 K (consumer 4 K, main 4 K, report 2 K, interrupt 2 K, shell 2 K, SMP work queue 2 K, system workqueue 1 K, idle;
≈ 16 K planned, the SMP work queue came with the upgrade path). The USB CDC stream image (`bash scripts/build.sh
frdm-stream`, no MCUboot) uses 93,824 B of RAM against 74,976 B for the same app on the timer path
(`bash scripts/build.sh frdm`): the USB device stack and CDC ACM add ≈ 18 K.

## Task 7: reference builds (`bash scripts/build-refs.sh`, `frdm_mcxn947/mcxn947/cpu0`, upstream samples unchanged)

The upstream samples at the pinned versions, as rebuilt for the board in M0 (`bash scripts/build-refs.sh all`,
`docs/results/m0/2026-12-02T081332Z-samples.log`). The refactor did not change them.

| Build | FLASH | RAM | Notes |
|---|---:|---:|---|
| `samples/boards/nxp/tflm_neutron` | 216,988 B | 165,264 B | NPU path builds with the fetched hal_nxp Neutron blobs |
| `samples/sysbuild/with_mcuboot`: MCUboot | 60,356 B | 33,536 B | default board layout (80 K boot partition: 73.7 %) |
| `samples/sysbuild/with_mcuboot`: app (signed) | 31,724 B | 4,560 B | |
| `samples/subsys/usb/cdc_acm` (device_next) | 71,712 B | 19,232 B | USB device stack + CDC ACM class |

Neutron sample ROM (`west build -d build/ref-neutron -t rom_report`, rebuilt at `4bc8897`:
[`footprint/ref-neutron-rom.log`](footprint/ref-neutron-rom.log)): its model `g_model` 95,152 B, TFLM 18,414 B, the
rest of `external/modules` 11,916 B (11.6 K: CMSIS-NN softmax 6,444 B, MCUXpresso drivers 4,804 B, Neutron TFLM glue
668 B), and 45,569 B (44.5 K) without debug paths (Neutron firmware kernels, libc and compiler runtime). So the Neutron
runtime costs at most ≈ 56 K (57,485 B) on top of TFLM. That is an upper bound: it also counts libc, runtime, driver
and CMSIS-NN code that our image partly has already (14,450 B without debug paths in
`docs/results/m2/2026-12-02T182005Z-footprint.log`).

**Design risk 1 (does model + Neutron runtime + MCUboot fit the layout?):** our app is 347.7 K (355,996 B, 46 % of the
769,898 B the slot leaves for the image). Adding at most ≈ 56 K of Neutron runtime and a Neutron-converted model (not
converted yet, Task 13; the sample's 92.9 K model is used as a stand-in, about twice our 46.7 K (47,800 B) INT8 model,
and our CPU model is still counted) gives ≈ 500 K, about two thirds of the slot. MCUboot is 50.3 K (our build) / 59 K
(sample) in an 80 K partition. RAM: the sample uses 161 K (mostly its tensor arena); ours is 80.9 K, and 91.6 K with
the USB CDC stack (the `frdm-stream` image), leaving more than 220 K. The layout in plan.md stands; no change. The
slot margin is smaller than the earlier estimate (≈ 350 K, under half), which came from the stale build.
