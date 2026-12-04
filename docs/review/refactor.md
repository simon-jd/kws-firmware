REVIEW: DONE

# Refactor summary: the pre-board code

The review is [refactor-review.md](refactor-review.md) (reviewed tree `3859d76`; `2ba1ffd` adds the review): 49
findings, 6 Critical, 19 Important and 24 Minor, and a plan of 41 numbered steps (P1–P41, plus R8). This page says
what the refactor changed and why, which findings it closed and with what proof, what it left open and why, and how
the end result was checked. Commit shas are on the main branch.

## What changed and why

The refactor kept the behaviour the design fixes (frame ownership, the two-level overload policy, the accounting,
the wire format, the debugging instrumentation, the entry points `scripts/board-detect.sh` and
`scripts/board-test.sh`) and the pinned versions. It removed copies, fixed what the review found wrong, and put a
test behind each fix.

| Area | Before (`2ba1ffd`) | After |
|---|---|---|
| Accounting rules | Four copies (`kwshost check`, `tests/board/checks.py`, `tests/app/test_pipeline.py`, the plan) that disagreed; only the last S line checked; the timer rule `lost >= drop` also applied to the stream path | One rule set, `host/kwshost/seqcheck.check_accounting(path=timer\|stream\|unknown)`, used by all three; every S line checked; final-line rules only on settled lines. `kwshost check` says `CHECK INCOMPLETE` (exit 3) when it cannot tell the input path |
| Device-line parsing | Five parsers (compare, report, board harness, app tests) | `host/kwshost/results.parse_line`; host constants in `host/kwshost/constants.py`; ring size read from the V line (`slots=`) |
| Firmware identity | `slot=` printed the flash-area ID; `git=` frozen at the first configure; no way to see an unprogrammed audio partition | `slot=0/1` (`-1` without MCUboot, `-2` for a flash area that is neither slot); `git=` from `git describe --always --dirty` on every build (`app/cmake/kws_git.cmake`); `clip=<crc32>` and `slots=` on the V line |
| Real-time path | MFCC column phase followed the push count; `kws stats`/`reset` waited for the ring to drain; idle cycle-counter wraps lost; warm-up boundaries in a gap counted as skips; dropped-seq range never printed | Column phase follows seq (`kws_fe_align`, verdict `start`); control requests served after every frame, `kws reset` keeps a drop mark; `k_cycle_get_64`; only full-window boundaries counted; `dfirst=`/`dlast=` on the S line; the `kws features` dump printed by the report thread |
| Builds | `build.sh -p auto` could keep a stale CONF_FILE: a board image without FPU and CMSIS | Configure stops when a board build lacks its board conf; `build.sh` builds every target pristine |
| Board harness | Logs named by date and appended; VCOM detection case-sensitive and unlike `board-detect.sh`; lines printed while flashing read as the banner; the clip not programmed by default; `smp.sh upgrade` never marked the image for test | Logs named by a UTC session stamp; one VCOM rule (`scripts/lib/vcom.sh`); flashing output logged as notes, then an explicit reset; clip programmed with the first flash of a session; clip address from the devicetree (`scripts/lib/clip_addr.sh`); upload, mark for test, check pending, reset |
| Host tools | `kwshost send`/`throughput` fixed at 1 Mbaud and a WAV; `throughput` passed at 33,900 B/s; the Python wire decoder classified rejects unlike C | `--baud`, `--clip`; 64,000 B/s threshold; reject classes as in C (ztest `test_reject_classes`) |
| Tests | The stream restart and garbage scenario in `scripts/qemu_stream.py` with its own QEMU and pty code; no test computed the recovery times | `tests/board/test_m1_input.py::test_stream_restart_and_garbage` (QEMU and board); host-timestamped recovery times for M2 overload and M3 reboots |
| ML pipeline | Tests read git-ignored `build/ml`; dataset download and checksum only in docs; feature cache never invalidated; `expected_features.csv` made by a separate script; model.md hand-edited | Tests use the committed model; `python -m kws.data fetch` checks the `docs/versions.md` sha256 values; cache key hashes sources, seed and dataset; one pass writes both CSVs; model.md's Reproduce block generated and pinned by a test |
| Reproducibility | Host tools unpinned, pytest rootdir outside the repo; Zephyr pinned by tag; `uv run` could re-lock `ml/uv.lock`; the GitHub workflow drifted from `scripts/ci.sh` | Root `pyproject.toml` and `host-constraints.txt`; Zephyr by commit, SDK checksums embedded, `uv run --locked`; `.github/workflows/ci.yml` runs `scripts/ci.sh` on the Zephyr v4.5.0 CI image (it has never run: no remote) |
| Docs | Plan interfaces from the first design; README a placeholder that listed an NPU build | Plan Interfaces as built (ring.h, sched.h, frame_wire.h, every device line); README says what is reused and what is designed here, and that milestone 4 is CPU-only without `neutron-converter` |

## Findings fixed

"Fails first" means the fix commit's test, run on the parent commit's code, fails, and passes on the fix commit.
Those runs, the mutation runs and the disassembly are in the build host's evidence archive. For this summary the
host and ML ones (F04, F06, F09, F10, F11, F15, F16, F17, F20–F25) were run again on fresh copies of each parent and
fix commit, with the same outcome.

### Critical (6)

| ID | Finding | Closed by | Proof |
|---|---|---|---|
| F01 | The clip pointer added the flash base twice | `d46617a` | A `BUILD_ASSERT` that the clip lies inside the mapped flash (`app/src/clip.c`) does not compile with the old expression. On the board the clip is read from flash: the first 20 windows of M0 match `app/audio/expected_results.csv` (`docs/results/m0.md`) |
| F02 | `build.sh -p auto` kept a stale CONF_FILE, so a board image was built soft-float without CMSIS | `c90d7ef` | The configure check in `app/CMakeLists.txt` fires on the stale `build/app-frdm-mcuboot`; a pristine build passes it |
| F03 | `docs/results/footprint.md` and the design risk 1 verdict came from that stale build | this pass | Remeasured from a pristine build of the final code in a fresh worktree ([Step 3](#step-3-regression-and-remeasured-numbers)) |
| F04 | `smp.sh upgrade` never marked the image for test | `538731b`, `ecc37d7` | `host/tests/test_smp.py` (a fake smpmgr records the calls): 8 tests fail first. The swap on the board is milestone 3 |
| F05 | The banner's `slot=` printed the flash-area ID (always 1) | `e5ce7fb` | No failing test is possible on QEMU (`mps2/an521/cpu0` has no MCUboot partitions in Zephyr v4.5); the proof is the disassembly of a frdm-mcuboot build before and after. On the board the MCUboot image prints `slot=0` (`docs/results/m0.md`) |
| F06 | The board harness read V and U lines printed while flashing | `d8b0731` | `host/tests/test_board_flash.py::test_lines_printed_while_flashing_are_not_the_banner` fails first. One residual (below), closed with milestone 2 |

### Important (19)

| ID | Finding | Closed by | Proof |
|---|---|---|---|
| F07 | MFCC column phase followed the push count, not seq | `2bc0299` | `test_m1_input.py::test_stream_alignment` (odd start, a 101-frame hole, restarts) fails on the old consumer; the features ztests `test_align_odd_seq_ends_column` and `test_align_after_odd_uncovered_hole` fail on a `kws_fe_align` that ignores seq. The stream test passes on the board (`docs/results/m1.md`) |
| F08 | `kws stats`/`reset` starved until the ring drained | `06dd31f`, `c5c874f` | `test_m2_realtime.py::test_stats_and_reset_under_overload` fails first (`kws stats` not answered within 2 s under overload); ztest `test_reset_drop_mark` pins the reset's drop mark, and `c5c874f` keeps it across a second reset (the ztest fails when the old marking is put back) |
| F09 | `kwshost check` flagged gap-run windows and restarts as misaligned | `fe2b141` | 7 tests in `host/tests/test_seqcheck.py` fail first. The device keeps its semantics (below) |
| F10 | "`lost >= drop` at level 0" is false on the stream path | `3d61daf`, `8ba09d9`, `16b5c74` | 8 tests in `test_cli.py` and `test_seqcheck.py` fail first. A log with no input path takes only the rules both paths share, and `kwshost check` then reports `CHECK INCOMPLETE` |
| F11 | The accounting invariant was coded four times and the rules diverged | `dedf5ef`, `d95ed17`, `1c5c55d`, `c6a123e` | 11 tests fail first (e.g. `test_board_checks.py::test_invariants_matches_seqcheck`); `d95ed17` applies the timer lower bound to settled lines (5 tests fail first); `1c5c55d` rejects an S line without `lvl` or `rep_lost`. One residual (below), closed with milestone 2 |
| F12 | Warm-up boundaries inside a gap counted as skipped windows | `4eb4c77`, `2a9e730` | Ztest `test_warmup_gap_not_skipped` fails first on its `win_skip` assertion; `2a9e730` adds the start-phase case (it fails when the phase reset is removed) |
| F13 | Stream timestamps lost 28.6 s cycle-counter wraps while idle | `b1ccb88` | `test_m1_input.py::test_timestamps_after_idle` fails first; it passes on the board after a 33.6 s idle (`docs/results/m1.md`) |
| F14 | Banner `git=` frozen at the first build, never `-dirty` | `44c93b0` | `tests/app/test_banner.py::test_banner_git_is_the_tree` fails on the old build |
| F15 | The first board run could test an unprogrammed audio partition | `689939d`, `cf2af29` | `host/tests/test_results.py::test_banner_clip_and_slots` and 5 tests in `test_board_flash.py` fail first. On the board an erased partition shows as `clip=d1ee8a12` and the banner test fails with its hint (`docs/results/m0.md`) |
| F16 | VCOM auto-detection was case-sensitive, `board-detect.sh` was not | `021e186` | 7 tests in `host/tests/test_board_port.py` fail first |
| F17 | `kwshost send`/`throughput` hard-coded 1 Mbaud and needed a WAV | `51aa6a7` | 5 tests in `host/tests/test_cli.py` fail first |
| F18 | The sched tests never dropped a frame (`lost_seq` untested) | `9779dda`, `364c2c3` | Test refactor: the tests pass on the old code and 3 of them fail on the `lost_seq += MIN(missing, stride)` mutant |
| F19 | The C wire tests never rejected a wrong magic; n/length mismatch untested | `0c888ff` | Test refactor (C and Python): they pass on the old code and fail on the wrong-magic mutant |
| F20 | Board logs named by date and appended | `91d793b` | 7 tests in `host/tests/test_board_logs.py` fail first |
| F21 | The `*.log` ignore rule kept `docs/results` logs out of git | `473c69e`, `c8339da` | `host/tests/test_repo_config.py::test_board_evidence_logs_are_not_ignored` fails first |
| F22 | The ML tests read git-ignored `build/ml`, so `ci.sh all` stopped | `7bc3c34` | `ml/tests/test_model.py::test_committed_model` fails first in a `git archive` copy |
| F23 | Dataset download and checksum existed only in docs | `7b55811`, `bb75df5`, `b280c04` | The 5 tests that `7b55811` adds to `ml/tests/test_data.py` fail or error first (with a local fake archive). The real download is open (below) |
| F24 | The committed model could not be regenerated; the Reproduce block was partial | `ebe873b`, `e584a95` | Documented: model.md's Reproduce block is generated from the pipeline commands and pinned by `ml/tests/test_docs.py` (both tests fail first); `app/model/model_data.c` is the root artefact (training code unchanged, see Decisions) |
| F25 | The GitHub workflow drifted from `ci.sh` (old SDK, twister only) | `fc30dc4`, `7fa8337` | `host/tests/test_repo_config.py::test_workflow_follows_ci_sh_and_zephyr_ci` fails first. The workflow has never run (no remote), as the file says |

### Minor (24)

| ID | Finding | Disposition | Commits |
|---|---|---|---|
| F26 | `kws features` printed 1.5 KB from the inference thread | fixed (`test_features_dump_keeps_deadline` fails first) | `4e2183d` |
| F27 | No test computed the overload recovery time | refactored (tests) | `edefcee`, `bbb025a` |
| F28 | The M3 harness could not record the reboot recovery time | refactored (unit-tested; the test itself is board-only) | `edefcee`, `448970a` |
| F29 | `kwshost throughput` passed at 33,900 B/s | fixed | `cb37753` |
| F30 | The Python wire mirror classified rejects unlike C | fixed (differential 945 to 0 mismatches) | `03e812f` |
| F31 | `kwshost check` and the M1 tests validated only the last S line | fixed | `dedf5ef` |
| F32 | KWS lines parsed in five places; `report` dropped S fields and counted E lines as malformed | fixed + refactored | `58b52fd`, `5806ed1` |
| F33 | Plan Interfaces and the device-line contract no longer matched the code | documented | `b2efdeb`; this pass: Task 12 `act=` values, the `rep_lost` row, the `lost_seq` comment |
| F34 | As-built notes, test references and how-to comments drifted | documented | `83e38b0`, `ebe873b`, `7fa8337`, `4acebb5`, `b3635db` |
| F35 | README placeholder; README and STATUS claimed an NPU build | documented | `4acebb5`, `83120b6` |
| F36 | model.md rounded 99.9993 % to "100.00 %"; GPU commands without the lock | fixed | `3eff0b8`, `e584a95` |
| F37 | Stride, window and slot constants hard-coded; hwm check vacuous | fixed (`slots=` on the V line; the pipeline test passes at 16 slots; no failing-first run; at 8 slots it fails, see below) + refactored | `b3683ac`, `c85d037` |
| F38 | `KWS_FRAME_F_STREAM` never set; `inflight_seq` undocumented | refactored | `d8d93a1` |
| F39 | Host tools unpinned; pytest rootdir was `$HOME` | fixed | `d7cdc47`, `d3dfb51` |
| F40 | Pinning and idempotence gaps (manifest, setup, CI) | fixed | `11aa54b`, `fc30dc4`; this pass: the plan's `uv run` lines under the lock test |
| F41 | Feature cache never invalidated | fixed | `9a144f1` |
| F42 | QEMU launch logic duplicated; `qemu-stream` diverged from `tests/board` | refactored | `7fa8337`, `ca48af1` |
| F43 | `flash.sh` hard-coded the audio partition address | fixed | `90f0513` |
| F44 | `expected_features.csv` generated separately, nothing pinned it | refactored (byte-identical test) | `e363e7c` |
| F45 | A stream session of 100 frames or fewer is discarded as old, not a restart; comments said otherwise | documented | `b2efdeb`; this pass: the stream producer's comment |
| F46 | First and last dropped seq never reached an output line | fixed (`dfirst=`/`dlast=` on S) | `8cba978` |
| F47 | Expected labels for windows 13, 14, 16 are exact INT8 ties | open | |
| F48 | Polled printk busy-waits about 10 % of the CPU and skews M4's CPU busy | open (partly answered) | |
| F49 | Build variants defined twice (`build.sh` and `sample.yaml`) | open | |

Totals: Critical 5 fixed and F03 remeasured in this pass; Important 16 fixed, 2 test refactors, 1 documented;
Minor 12 fixed, 5 refactored, 4 documented, 3 open.

## Left open, and why

The F06 and F11 residuals and the 8-slot ring entry were left open by this pass and closed by the milestone 2
work merged after it (`1875b8b`); each entry says how.

- **F47** (INT8 ties at windows 13, 14, 16): the expected label of those windows is only the arg-max tie-break, so a
  1 LSB change in the board's front end could flip it. So far it has not: the first 20 windows of M0 on the board,
  which include all three, match (`docs/results/m0.md`). A top-1/top-2 margin column would be added only if a
  mismatch appears at these windows.
- **F48** (polled printk CPU share): the report thread's print time is now on the S line (`t_rep`, with `t_fe`,
  `t_inf` and `t_busy`), so the M4 CPU busy figure can be read with and without printing. Whether the console output
  should change (buffered or interrupt-driven) is decided on the first board M4 numbers.
- **F49** (build variants twice): not worth the churn. The copies use the same conf and overlay files (the twister
  MCUboot scenario signs with MCUboot's default key; the next/fault images exist only in `build.sh`), and routing
  `build.sh` through `west build -T` would touch the board entry points.
- **F06 residual**: in a boot that flashes, lines printed between the end of flashing and the explicit reset are
  read as output of the reset boot, and in a reset-only boot the console lines start at attach, so they can hold the
  tail of the previous boot. The V-line checks are not affected (same image) and the accounting rules hold per line,
  but the stream image's `KWS I stream=ready` could be read from the boot the reset then ends. Closed with the
  milestone 2 harness work: `0ee27b3` logs every line up to the reset boot's own first line as a note, and `4785755`
  waits after a flash for a runner boot that starts late.
- **F11 residual**: the timer lower bound (a drained ring has `lost >= drop`) applies at `lvl == 0`, and the periodic
  S lines that `test_slow_consumer` reads as recovered are printed right after an inference, with 5 to 7 frames
  queued, so the bound never fires there. `test_stats_and_reset_under_overload` and `tests/app/test_pipeline.py`
  assert `lost == drop` after recovery; `test_slow_consumer` does not yet. Closed with milestone 2: `6286fd0` also
  counts a line as settled once more frames have arrived since it than the ring holds, so the bound runs on the
  recovered S line at any `lvl`.
- **8-slot ring after an overload** (found while checking F37): on QEMU, a build with `CONFIG_KWS_RING_SLOTS=8`
  recovers after `kws inject 0`, but more slowly than `tests/app/test_pipeline.py::test_overload_then_recovery`
  allows, so that test fails. Frames keep being dropped for about 6 s of emulated time after `kws inject 0` (the
  last dropped frame is seq 1819); then the ring drains, `drop` stops growing, `rep_lost` stays 0 and every window
  from 182 on is `gap=0 miss=0`. The test reads 30 results after `kws inject 0` and then expects 150 windows with no
  gap; the first 40 printed windows of those (141 to 181; 176 was not printed) still carry one. Builds with 16 slots
  and the default 32 recover within that budget and pass. A likely cause of the slow catch-up: every dropped frame
  is still silence-filled at a real frame's front-end cost, and an 8-slot ring (80 ms) leaves little room for that
  fill plus an inference, so the ring keeps overflowing for a while before the consumer gets ahead. Closed with
  milestone 2: with 8 slots the skip rule can never fire (the scheduler sees at most 7 queued frames, below
  `KWS_SKIP_BACKLOG` 10); on the board an 8-slot build recovered in 1.1–1.3 s against 0–0.12 s with 32 slots
  (`docs/results/m2.md`, "Ring size and the skip rule"), and `9ce0e2c` makes the build reject `KWS_SKIP_BACKLOG >=
  KWS_RING_SLOTS - 1`, so an 8-slot build no longer compiles. The default image is not affected.
- **F23 residual**: the real download from the dataset's host has not been run here; the data were already on the
  build host, and `kws.data fetch` was tested with a fake archive and adopts a complete extraction.

## Decisions

The review's open design questions were settled with the safe default (each can be revisited):
- No self-test verdict deadline or confirm retry: an image that never reaches 30 non-gap windows, or whose confirm
  write fails, stays unconfirmed and reverts at the next reset.
- No session-start control frame (the wire format stays as it is). A new stream after a session of 100 frames or
  fewer needs a device reboot when the host uses `kwshost send` (it always starts at seq 0), or a
  `FrameSender(seq0=…)` start more than one window behind (plan Interfaces). The review's note that
  `kwshost send --seq0` works around this is wrong: the CLI has no such option.
- No host send time in the ring slots (`struct kws_frame` stays as the debugger shows it).
- The training code is unchanged; `app/model/model_data.c` stays the root artefact.

Also kept on purpose (the review's "What deliberately stays"): gap-run R lines keep their frame's seq; `inf_us`
includes the `kws inject` delay; S `proc` stays "frames released from the ring" (accepted = `proc - old`);
`check_sequence`, `inflight_seq`, the consumer glue in `consumer.c`, the run-based `KWS_STATS_EVERY`, the C/Python
wire mirror and its generated tables; no QEMU MCUboot + SMP test; the pinned versions.

## Step 3: regression and remeasured numbers

Where: a new detached git worktree of the final code, next to the main checkout, with an empty `build/`. The
pinned toolchain, the Zephyr modules, the Python environments and the datasets are linked in from the main checkout
(read only), and `build/ml/eval.json` (the training run's output, git-ignored) is copied in so that
`test_model_md_agreement_line_matches_eval_json` runs instead of skipping. The review's plan asks for a clean
worktree at the final commit; placing it beside the main checkout leaves the main checkout untouched.

What ran there: `bash scripts/ci.sh fast`, `twister`, `ml` and `board-selftest`, then `bash scripts/build.sh` for
the eight targets (`qemu-m33`, `qemu-m33-stream`, `frdm`, `frdm-stream`, `frdm-stream-vcom`, `frdm-mcuboot`,
`frdm-mcuboot-next`, `frdm-mcuboot-fault`), each pristine.

Results (2026-12-02, tree of `h2: refactor summary`, every step passed on its first run). The logs are in
[`docs/results/refactor/`](../results/refactor/), worktree path shortened to `.`: `2026-12-02T180351Z-regress.log` is
the run's summary (each step's result lines and the eight builds), and `…-ci-host.log`, `…-ci-fast-ztest.log`,
`…-ci-twister.log`, `…-ci-ml.log` and `…-board-selftest.log` are the steps' outputs. The eight whole build logs stay
in the build host's evidence archive.

| Step | Result |
|---|---|
| `ci.sh fast` | host tests 305 passed; `lib/kwscore` ztests 12 of 12 configurations, 74 of 74 cases |
| `ci.sh twister` | 16 of 20 configurations passed and 4 built only (the FRDM-MCXN947 scenarios); 82 of 82 cases |
| `ci.sh ml` | 47 passed, 1 skipped (`test_model.py`: it needs `build/ml/dscnn_int8.tflite`, a training output that is not committed) |
| `ci.sh board-selftest` (QEMU) | 16 passed, 6 skipped: 5 need the real board, 1 is the idle-wrap test that runs only with `KWS_SELFTEST_SLOW=1` |
| `build.sh`, 8 targets | all built |

The worktree had no changes after the run and was then removed.

Numbers the refactor could have changed:
- `docs/results/footprint.md` and design risk 1 (F03, plan step P39): remeasured from the pristine `frdm-mcuboot`
  build of that worktree with `bash scripts/footprint.sh`, `python scripts/footprint_summary.py` and the linker's
  memory regions (commit `h2: refactor results: footprint and design risk 1 from a pristine build`). The app is
  355,996 B, 46.2 % of the 769,898 B the slot leaves (the old table said 197,808 B and 25.7 %); static RAM 82,888 B
  of 320 K (74.7 % headroom); CMSIS-DSP 83,340 B and CMSIS-NN 57,610 B, which the stale build did not have. Design
  risk 1 becomes about 500 K with the Neutron runtime and a stand-in Neutron model, two thirds of the slot instead
  of "under half": it still fits, and the layout stays.
- `docs/results/model.md`: not re-run. Its inputs did not change: the committed model (`app/model/`), the dataset
  (its sha256 values in `docs/versions.md`), the Python front end (`ml/kws/features.py` gained only an entry point)
  and the C front end as the host build runs it (`ml/csrc/fe_host.c` unchanged; `features.c` gained only
  `kws_fe_align`, which the host build does not call). `ml/kws/evaluate.py` changed how the report is written
  (counts, rounding, the Reproduce block), not what is computed, and the ML tests check the report against the
  training run's `eval.json`.
- `README.md`: no measured numbers at the time of this pass (its figures were design constants: 32 slots, 10 ms
  frames, 100 ms, 30 windows); the board figures from m0–m2.md were added to it later.
- `docs/results/m0.md`, `m1.md`: board results of the milestones, made on the refactored code; not part of this
  pass.

## Commit range

The refactor is `2ba1ffd..` the commit that merges this pass into `main` (`2ba1ffd` adds the review itself).
`f73fe75` (one command for the per-commit fast tests) went in directly before the plan's phases, which were merged
as `6ef222b` (phase 1a, 8 commits), `d1cabca` (phase 1b, 9), `effadd4` (phase 2, 7), `c52f253` (phase 3, 36,
including the first board bring-up fixes), `8efe958` (ML pipeline follow-ups, 5) and `44f8bfa` (phase 4, 4), then
`83120b6` (the STATUS update for F35). Milestone and test-harness work is merged in the same range and is not part of
the refactor: `759b5b8`, `62baef9`, `3eedc8b` (milestone 4, host side), `db3100f` (milestone 0), `63db994`
(milestone 1), and `e863b24`, `f1850ed`, `9224430`, `1fb2147` (QEMU stream self-tests, the board stream buffer
guard and the milestone 4 capture checks).

This pass (Step 3 and this summary) is based on `63db994`: the plan's Task 12 `act=` values, the plan's `uv run`
lines under the lock test, the `lost_seq` and `missing` comments in `sched.h`, the stream producer's restart
comment, the report-queue wait in the plan's overload policy, the footprint remeasurement, and this page (three
commits: this page; its Step 3 results and this range; then the F37 correction, the 8-slot entry above and the
plan's design risk 1 figure).
