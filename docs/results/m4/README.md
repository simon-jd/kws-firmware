# M4 raw logs

The results page is [`../m4.md`](../m4.md). The files below are the build and board sessions' outputs as the tools
wrote them, NUL bytes from resets and trailing spaces included (`.gitattributes` keeps git from flagging the spaces).

| File | What it is |
|---|---|
| `2026-12-03T224220Z-build.log` | the clean `frdm-mcuboot` build at `9ef9c69ff5c6`: git state before and after, `command -v neutron-converter` |
| `2026-12-03T224220Z-image.log` | SHA-256 of that build's images, the git id strings in `zephyr.bin`, and the build options the page names |
| `2026-12-03T224313Z-board-test-m4.log`, `2026-12-03T224313Z-test_cpu_stage_timing.log` | `board-test.sh m4 -m m4` at `9ef9c69ff5c6`: pytest output and the test's log; the session the results come from |
| `2026-12-03T224433Z-board-test-m4.log`, `2026-12-03T224433Z-test_cpu_stage_timing.log` | the same command on the same build, the second session |
| `2026-12-03T203204Z-board-test-m4.log`, `2026-12-03T203204Z-test_cpu_stage_timing.log` | the same command at `e8cd4b5ff85f`, the earlier session |

## The one change: absolute paths

Absolute paths of the build host are replaced, and nothing else in the files is changed: the checkout becomes
`<checkout>` and any other path under the home directory starts with `<home>`. Only the pytest outputs had such paths
(their `rootdir` line). SHA-256 of the files before the replacement, for comparison with the build host's archive:

| File here | Paths replaced | SHA-256 of the source |
|---|---|---|
| `2026-12-03T224220Z-build.log` | 0 | `2b2c8b9e7df904daeff7bcd0ae25671e414c9afc2d17ba5554ea54c33526b980` |
| `2026-12-03T224220Z-image.log` | 0 | `79fd518ac24fbcabd13667358cd32c8f20b6f60f94c5db944c404e9fdbae2ab0` |
| `2026-12-03T224313Z-board-test-m4.log` | 1 | `21db09cecb4d4f32a45ea864584598922811a59c05c0570993b19f617c651fba` |
| `2026-12-03T224313Z-test_cpu_stage_timing.log` | 0 | `63b5df48ed8fef5036fafc1a74c5912bf2f5ba0c390e255f1c96e7cd8b14356e` |
| `2026-12-03T224433Z-board-test-m4.log` | 1 | `91d72f9778313b9383e79bcd7cc5dca12507bd40d5ae1bcb57afcfbc18f572ca` |
| `2026-12-03T224433Z-test_cpu_stage_timing.log` | 0 | `d59a212536cafb543dc726ce9f12a3221926fe02f14a185707a3f0cde3863ed3` |
| `2026-12-03T203204Z-board-test-m4.log` | 1 | `a10f428a15e8aa9ff693f984c9f641a5c6c82c89024028b83c6a907d52ae4ce4` |
| `2026-12-03T203204Z-test_cpu_stage_timing.log` | 0 | `7940425733e7e49a71606138f970d366ab09e2442635785c2312ed36997cb4a0` |
