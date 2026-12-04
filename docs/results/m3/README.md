# M3 raw logs added on 2026-12-03

The results page is [`../m3.md`](../m3.md). The files below are the 2026-12-03 board sessions' outputs as the tools
wrote them, NUL bytes from resets and trailing spaces included (`.gitattributes` keeps git from flagging the spaces).
The 2026-12-02 files in this directory were committed earlier, and differently: their console copies leave out
terminal control sequences, the NULs at reset and trailing padding.

| File | What it is |
|---|---|
| `2026-12-03T195915Z-smp-state.log` | `smp.sh state` before any flashing on 2026-12-03 (VCOM `USEC_INITIALIZED` on its second line) |
| `2026-12-03T200227Z-board-test-m3.log`, `2026-12-03T200227Z-test_*.log` | `board-test.sh m3 -m m3` at `4760bd5f104b`: pytest output and one log per test |
| `2026-12-03T202115Z-board-test-m3-swap.log`, `2026-12-03T202115Z-test_reset_during_swap.log` | `board-test.sh m3-swap -m m3 -k test_reset_during_swap` at `4760bd5f104b` |
| `2026-12-03T205326Z-build.log` | `scripts/build.sh` for `frdm-mcuboot`, `frdm-mcuboot-next` and `frdm-mcuboot-fault` at `de558c5c875e`, with the checkout's git status before and after |
| `2026-12-03T205326Z-images.log` | SHA-256 of the three `zephyr.signed.bin` and the revision string found in each |
| `2026-12-03T213239Z-board-test-m3.log`, `2026-12-03T213239Z-test_*.log` | `board-test.sh m3 -m m3` at `de558c5c875e`: the session the results come from |

`4760bd5f104b` and `de558c5c875e` are work-branch commits that are not in main's history; on main both are `dce5e72`
(`../m3.md`, under the session table).

## The one change: absolute paths

Absolute paths of the build host are replaced, and nothing else in the files is changed: the checkout the session ran
in becomes `<checkout>`, the directory the `2026-12-03T200227Z` session wrote its per-test logs to (outside the
checkout) becomes `<log-dir>`, and any other path under the home directory starts with `<home>`. Only the pytest outputs
had such paths. SHA-256 of the files before the replacement, for comparison with the build host's archive:

| File here | Paths replaced | SHA-256 of the source |
|---|---|---|
| `2026-12-03T195915Z-smp-state.log` | 0 | `7ecf26d361a1886ba9f08735c70c0498550a0d8f1abb69ec3fdddb18b1b02a68` |
| `2026-12-03T200227Z-board-test-m3.log` | 8 | `ecd4303880fb5fc4048ca59395914860f097dabf2997da227441bbd41bc8a1e4` |
| `2026-12-03T200227Z-test_flash_erase_keeps_inference_speed.log` | 0 | `0aa21933b1f9626365df7b7b656e561e5d37893a146a001bf183ac2dd4cc96c4` |
| `2026-12-03T200227Z-test_reset_during_swap.log` | 0 | `65f0ecfd6bb2ca6cac7735354ebdb15886888011b4e524a04a9905eee97835c5` |
| `2026-12-03T200227Z-test_reset_during_upload.log` | 0 | `6705eef9a45c3a2a2bb95f810b5d44d47295b98760bc084774df2711588b1b6f` |
| `2026-12-03T200227Z-test_selftest_verdict.log` | 0 | `12e846c045d9f3602a047f11f25ff7d224fa3b7b541c18fa198088e47a1d0e49` |
| `2026-12-03T200227Z-test_upgrade_and_revert.log` | 0 | `405d6a3e287427c5ebac065143b33e74136c4e9e6dc2a67bbb71ad3d5451319e` |
| `2026-12-03T202115Z-board-test-m3-swap.log` | 1 | `b58cbeb12fdb1d16ac8d0a995151a6aacf0861d3031ad48807f6f9290ca147bc` |
| `2026-12-03T202115Z-test_reset_during_swap.log` | 0 | `2ab9271dbe47dea2e6f71353507e85efa5e8934509935dbe2bd5342465a9feb6` |
| `2026-12-03T213239Z-board-test-m3.log` | 1 | `fd46d50cd9e9ca091b196441bf068b4c9909230ae7398bda6e9b9faa6b976e5f` |
| `2026-12-03T213239Z-test_flash_erase_keeps_inference_speed.log` | 0 | `dc7871836bf24277f9bd3149233d2a101ba792275bd807d051bd6c6e8d048647` |
| `2026-12-03T213239Z-test_reset_during_swap.log` | 0 | `3aa3fb13f366e3c4702a6bc8d414ed73d585872874789dbbd44356ed2aec4a7e` |
| `2026-12-03T213239Z-test_reset_during_upload.log` | 0 | `322b7f14fa8a9d8b23b5f04522c000b09f04dab73bd16eb92ea1418864c082d4` |
| `2026-12-03T213239Z-test_selftest_verdict.log` | 0 | `be0c9bb0169e1d2c21cf66a1724c3b0597ca9de52296b07ac919cc79e9142b4d` |
| `2026-12-03T213239Z-test_upgrade_and_revert.log` | 0 | `319a111a889d38bf4a56452155744d2ed0225ef0433b2dee8eeeff4fe2585254` |
