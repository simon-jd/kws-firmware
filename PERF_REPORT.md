# Reference keyword-spotting replay

**Median host throughput rose from 1,518 to 3,413 utterances/s on CPU 4** (2.25×). The same change improved throughput on CPU 28, from 710 to 1,668 utterances/s (2.35×). Each run processed all 4,890 one-second test recordings. The reference FFT in the host and QEMU build changed. The board uses CMSIS-DSP and its timing is unaffected by this change.

## Mechanism and limits

A separately instrumented replay timed each real FFT. On CPU 4 it took 95.1% of the front end and 71.2% of the entire PCM-to-model-output interval. Each of 49 feature columns used a 256-point complex FFT and a real-spectrum split, evaluating 1,279 pairs of sine and cosine values. All those angles lie on the same grid. The new implementation generates the grid with the existing MFCC tables and indexes it with a power-of-two stride at each butterfly stage. Double-precision angles still round once to float. The generator adds 2 KiB of constant storage for the reference path. CMSIS-DSP builds exclude it.

Afterward the FFT occupied 74.6% of frontend time and 27.5% of the whole replay. Even eliminating that remaining 27.5% would bound further speedup from FFT work alone at about 1.38×. Quantization, LiteRT, data movement and the Python wrapper remain.

| Workload | Original | Shared grid |
| --- | ---: | ---: |
| CPU 4 front end P50 / P95 / P99 / P99.9, µs | 460 / 643 / 888 / 2,209 | 89 / 167 / 254 / 579 |
| CPU 4 complete P50 / P95 / P99 / P99.9, µs | 616 / 861 / 1,195 / 3,091 | 247 / 462 / 711 / 1,484 |
| CPU 4 throughput, clips/s (sample CV) | 1,518 (9.4%) | 3,413 (19.6%) |
| CPU 4 process CPU time per pass, s | 3.225 | 1.437 |
| CPU 28 front end P50 / P95 / P99 / P99.9, µs | 903 / 1,105 / 4,621 / 4,660 | 168 / 518 / 610 / 892 |
| CPU 28 complete P50 / P95 / P99 / P99.9, µs | 1,258 / 1,516 / 6,436 / 6,520 | 516 / 1,610 / 1,824 / 2,650 |
| CPU 28 throughput, clips/s (sample CV) | 710 (13.6%) | 1,668 (20.6%) |
| CPU 28 process CPU time per pass, s | 6.890 | 2.989 |
| Correct predictions, every pass | 4,632 / 4,890 | 4,632 / 4,890 |

[CPU 4 measurements](docs/results/frontend/cpu4.jsonl) and [CPU 28 measurements](docs/results/frontend/cpu28.jsonl) contain all six alternating pairs per core and a separate instrumented pass for each implementation. Each cell reports the median of six run values. Percentiles use nearest ranks within each run. P99.9 uses five tail samples. Each pair improved throughput on both cores (two-sided exact sign test p = 0.03125 per core assuming independent pair signs). The shared workstation introduced variability. CPU 28 complete P95 increased 6.2%. Its initial instrumentation also overlapped another profiling process. CPU attribution above uses CPU 4. The process held both libraries and the loaded corpus, reaching 658,412 KiB on CPU 4. That peak cannot distinguish the memory cost of either library.

## Correctness and provenance

Every clip enters as 100 ordered frames of 160 PCM samples. The combined digest of **all 2,396,100 FP32 coefficients and all 58,680 INT8 scores** matched on every run. Tests also cover silence, impulses, large alternating samples, clipping, seeded noise and the exact rounded twiddle values of every stage. The host suite passed 741 tests plus the new paired-capture audit. The ML suite passed 60 tests with one TensorFlow conversion warning. No board firmware was changed.

The [earlier paired board captures](docs/results/m4.md#five-differing-outputs) show five disagreements in 200 overlapping windows. The [source timeline](app/audio/clip_timeline.csv) assigns a label per complete one-second slot. Windows 75 and 195 span right/on, 118 spans go/silence, and 133 and 136 span yes/no. None has a unique slot label. Both engines matched all 20 slot-aligned windows, with repeated examples from a deliberately selected loop. That is a functional check. The 4,890-example host result cannot establish Neutron accuracy.

## Reproduction

- Reference source `f80188cf1e3a511f12769777504249701b272349`, baseline harness `9ed93bbb73d2c504b6865064d31657ab4c535c35`, shared grid `3d0bcd60d22b51c627d3356283898e5f4cd6ecbc`.
- Intel i9-13900K (CPU 4 P-core, CPU 28 E-core), Ubuntu 26.04.1, Linux 7.0.0-48-generic, glibc 2.43. GCC 15.2.0, `-O2 -std=c11 -Wall -Werror -fPIC -shared -D_DEFAULT_SOURCE`, libm. Python 3.12.15, NumPy 2.5.5, LiteRT 2.4.0 with the shipped INT8 model and no default delegate.
- Start from full Git history and the verified Speech Commands v0.02 test directory. Use `uv run --locked --directory ml python -m kws.data fetch` to obtain the project datasets if absent. The benchmark verifies hashes of ordered PCM plus labels and of the flatbuffer. Input loading and compilation precede a 128-clip warmup. A separate 128-clip cooldown follows each measured pass. Each arm uses the same single-thread coprocessor-free replay and stores every output for verification.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 CUDA_VISIBLE_DEVICES="" taskset -c 4 uv run --locked --directory ml python ../scripts/bench_frontend.py
```

Use CPU 28 instead of 4 for the second series. Use `--test-dir` to select an existing official test directory.
