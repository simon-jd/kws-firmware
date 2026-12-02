# Footprint

## Task 6: app on `frdm_mcxn947/mcxn947/cpu0`, sysbuild + MCUboot

Build: `bash scripts/build.sh frdm-mcuboot` (Zephyr v4.5, zephyr/gnu, `-Os`, CONFIG_ASSERT=y, shell on,
TFLM with CMSIS-NN kernels, CMSIS-DSP FFT, hard-float). Reports: `bash scripts/footprint.sh` then
`python scripts/footprint_summary.py` (rom_report / ram_report of `build/app-frdm-mcuboot/app`).
The known clip lives in the `audio` partition on this board, so it is **not** part of the image.

### Against the memory layout (docs/plan.md)

| Item | Measured | Budget | Verdict |
|---|---:|---:|---|
| App image (`zephyr.bin`) | 197,808 B (193.2 K) | `image-0` 768 K (769,898 B usable after header/trailer) | fits, 25.7 % used |
| Signed app (`zephyr.signed.bin`) | 197,960 B | 768 K | fits |
| MCUboot (`zephyr.bin`) | 51,524 B (50.3 K) | `mcuboot` 80 K | fits, 63 % used |
| Clip | 384,000 B | `audio` 432 K | fits (flashed once, separately) |
| App RAM (static) | 72,904 B (71.2 K) | 320 K | 22.2 % used, **77.8 % headroom** (≥ 20 % required) |
| TFLM arena | 23,028 B used of 32,768 B configured | ≤ 64 K | 70 % of the configured arena |

The arena use is from TFLM `arena_used_bytes()` printed in the `S` line (`ram_arena=`) on QEMU `mps2/an521/cpu0`
with the same CMSIS-NN kernels; it is re-read on the board with the peak RAM in Task 11. `KWS_ARENA_SIZE` stays
32 K (≈ 9.5 K margin for kernel scratch differences, e.g. if the MVE/DSP paths pick other scratch sizes).

### ROM breakdown (197,788 B)

| Part | Bytes |
|---|---:|
| Model flatbuffer (`kws_model_data`) | 47,800 |
| TFLM runtime + kernels | 34,260 |
| CMSIS-NN / CMSIS-DSP and other modules (rest of `external`) | 8,260 |
| App code (excl. model) | 3,064 |
| `lib/kwscore` (ring, sched, wire, features + tables) | 7,810 |
| Zephyr: shell 17.6 K, drivers 13.7 K, kernel 9.3 K, arch 4.0 K, lib 3.1 K, other subsys 1.9 K | 52,112 |
| Hidden / no paths (libc, libgcc, vectors, rodata without debug paths) | 42,428 |
| Generated (`OUTPUT_DIR`) | 1,978 |

### RAM breakdown (72,427 B in ram_report)

| Part | Bytes |
|---|---:|
| TFLM arena (`arena`, static) | 32,768 |
| Frame ring `slots` (32 × 332 B) | 10,624 |
| Feature extractor state `fe` (+ CMSIS-DSP RFFT) | 5,144 |
| Consumer (`kws_infer`) stack | 4,096 |
| Main stack | 4,096 |
| Report thread stack + msgq | 4,088 |
| Shell (UART backend, stack) | 3,735 |
| Rest of app (feature ring 49×10 floats, model I/O buffers, sched) | ~2,500 |
| Zephyr kernel (idle/ISR stacks, objects) + other subsys | 12,326 |

Budget check against plan.md: ring 10.4 K (≈ 10.5 K planned), feature ring ≈ 2 K, arena 32 K (≤ 64 K), stacks
≈ 18 K incl. shell (≈ 16 K planned). USB buffers (≈ 8 K) are added by the stream build in Task 7.

## Task 7: reference builds (`bash scripts/build-refs.sh`, `frdm_mcxn947/mcxn947/cpu0`, upstream samples unchanged)

| Build | FLASH | RAM | Notes |
|---|---:|---:|---|
| `samples/boards/nxp/tflm_neutron` | 216,608 B | 165,264 B | NPU path builds with the fetched hal_nxp Neutron blobs |
| `samples/sysbuild/with_mcuboot`: MCUboot | 60,356 B | 33,536 B | default board layout (80 K boot partition: 73.7 %) |
| `samples/sysbuild/with_mcuboot`: app (signed) | 31,724 B | 4,560 B | |
| `samples/subsys/usb/cdc_acm` (device_next) | 71,712 B | 19,232 B | USB device stack + CDC ACM class |

Neutron sample ROM (rom_report): its model `g_model` 95,152 B, TFLM 18,414 B, the rest of `external`
(Neutron driver + MCUXpresso glue) ≈ 11.9 K, and ≈ 45.6 K without debug paths (Neutron firmware blob, libc).
So the Neutron runtime costs ≈ 57 K on top of TFLM.

**Design risk 1 (does model + Neutron runtime + MCUboot fit the layout?):** our app is 193.2 K; adding ≈ 57 K of
Neutron runtime and a Neutron-converted model (not converted yet, Task 13; the sample's 95 K model is used as a
stand-in, about twice our 47.8 K INT8 model) gives ≈ 350 K, under half of the 768 K slot. MCUboot is 50.3 K (our build) / 59 K (sample) in an 80 K partition. RAM: the sample uses 161 K
(mostly its tensor arena); ours is 71 K plus the USB stack (≈ 15 K by the cdc_acm sample), leaving > 200 K. The
layout in plan.md stands; no change.
