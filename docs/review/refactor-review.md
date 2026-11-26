# H2 refactor review (pre-board code, 2026-11-25)

Scope: the whole repository at `3859d76` (code, tests, scripts, build files, docs), reviewed with fresh eyes
before the board arrives. No earlier review files existed (`docs/review/` was empty), so nothing was excluded.

Method: eight independent reviews, one per lens:
- (a) correctness against the contracts and design, in four parts: A1 concurrency and integer overflow on the
  real-time path; A2 overload policy and frame accounting under sustained overload; A3 MCUboot
  test/confirm/revert and what the memory layout leaves for stack and heap; A4 the host and ML contracts.
- (b) structure, (c) tests (in its own worktree, with mutation probes), (d) reproducibility, (e) docs against code.

Every finding was checked twice, once by reading the code and once by trying to reproduce it. A split result
went to a third check as tie-breaker. A completeness pass then covered what the lenses had not, and its
findings went through the same verification. Duplicates were then merged and the plan drafted; the Critical
findings were checked against the build artefacts before the plan was accepted.

Result: 94 findings reported, 91 survived verification, 3 refuted. Merged across lenses, that is 49 findings:
6 Critical, 19 Important, 24 Minor. Severities follow the adjustments made in verification. Every "Reproduce" line was
run or traced in review or in verification, either on the existing build artefacts or on a scratch build under
`build/review-scratch/`.

What was checked and found sound (no finding):
- SPSC ring memory ordering: single core; Zephyr's seq_cst builtin atomics publish head and tail after the slot
  access.
- The producer/consumer ownership flags and Zephyr's `ring_buf` use between the UART ISR and the stream thread.
- The `rx_sem` limit, the ISR read loop ending on a 0-byte read, the CDC ACM callback context, `K_SEM_MAX_LIMIT`.
- u32 head/tail and seq wrap (about 497 days at 100 Hz).
- MCUboot swap-using-offset with two equal 768 K slots: the linker region stays below the offset-adjusted limit,
  and the 354 K image is far below it. The exact imgtool trailer arithmetic was not reproduced.
- SMP over the shared console looks workable. The shell ISR diverts SMP bytes, the mcumgr workqueue (prio 3)
  outranks the report thread, and the shell line length (2 × 128) equals the 256-byte SMP MTU.
- The probe-flashed first image reports `img=confirmed`; there is no reboot loop.

Not covered (and why):
- Nothing ran on the board.
- Flash-driver stalls during an SMP upload, and their effect on the 10 ms timer, need the board.
- The USB/CDC ACM and workqueue stack sizes in the stream builds were not quantified.
- Thread stacks other than the consumer's can be read with `kernel thread stacks`, except in the VCOM build,
  which has the shell off.
- The CI container could not be inspected offline.
- `setup-tools.sh` was not rerun from scratch (about a 2 GB download).

## Findings

### Critical (6)

**F01. Clip pointer adds the flash base twice and points at 0x20194000**  
Where: `app/src/clip.c:21`, `app/src/producer_timer.c:24`, `app/boards/frdm_mcxn947_mcxn947_cpu0.overlay:37`  
Sources: A3-01. Action: fix (failing test first).

DT_REG_ADDR(audio_partition) is already the CPU address 0x10194000, because the devicetree generator applies the `ranges` of both the partitions node and the flash controller. clip.c adds DT_REG_ADDR(flash@0) (0x10000000) on top, so the pointer is 0x20194000. That is outside both flash and SRAM (SRAM ends at 0x20068000). The 10 ms timer ISR memcpy()s every frame from that address, so on every frdm timer image the first tick reads unmapped memory (BusFault), or at best reads data that is not the clip. This breaks M0 first results, M1 path 1, M2 and the M3 self-test. QEMU uses the embedded clip, so no existing test can see it.

Reproduce: `arm-zephyr-eabi-objdump -d build/app-frdm-mcuboot-next/app/zephyr/zephyr.elf --disassemble=kws_clip_samples` gives the literal `.word 0x20194000` (I re-checked it). devicetree_generated.h has partition_194000 REG_IDX_0_VAL_ADDRESS = 0x10194000. On the board: no KWS R line ever follows KWS V, and test_m0_boot::test_first_results times out.

**F02. build.sh -p auto keeps a stale CONF_FILE, so the default board images lack FPU, CMSIS-NN and CMSIS-DSP**  
Where: `scripts/build.sh:35`, `scripts/build.sh:33`, `scripts/build.sh:21`, `tests/board/conftest.py:32`, `app/boards/frdm_mcxn947_mcxn947_cpu0.conf:2`, `lib/kwscore/CMakeLists.txt:3`, `external/zephyr/cmake/modules/configuration_files.cmake:43`  
Sources: A4-01, D-02, E-02, A3-04. Action: reproducibility fix.

Zephyr searches boards/<board>.conf only when CONF_FILE is not already cached. build/app-frdm-mcuboot and build/app-frdm were first configured before app/boards/frdm_mcxn947_mcxn947_cpu0.conf existed (it came in 5d89a6a). build.sh rebuilds both with -p auto, which never refreshes the cache, so the documented command keeps producing a soft-float image with TFLM reference kernels and the reference FFT. That directory is the board tests' default --build-dir, the M3 0.1.0 base image and the image STATUS calls ready. M2 timing and the M4 CPU baseline would therefore be measured on the wrong configuration, and M3 would upgrade between two different configurations (next/fault use -p always). Separately, the kwscore file(GLOB) has no CONFIGURE_DEPENDS, so new sources are missed on incremental builds.

Reproduce: `grep ^CONF_FILE build/app-frdm-mcuboot/app/CMakeCache.txt` lists prj.conf only, while -next lists prj.conf plus the board conf (I checked both). The base .config has no CONFIG_FPU, CONFIG_CMSIS_DSP or CMSIS-NN kernels. zephyr.bin is 216,280 B for the base image and 354,584 B for -next. `bash scripts/build.sh frdm-mcuboot` (-p auto) keeps the stale cache.

**F03. footprint.md numbers and the design-risk-1 verdict come from the stale soft-float build**  
Where: `docs/results/footprint.md:5`, `docs/results/footprint.md:14`, `docs/results/footprint.md:18`, `docs/results/footprint.md:31`, `docs/results/footprint.md:44`, `docs/results/footprint.md:68`, `docs/plan.md:302`, `scripts/footprint.sh:7`  
Sources: D-01, E-01, A3-04, A4-01. Action: docs.

The document states 'TFLM with CMSIS-NN kernels, CMSIS-DSP FFT, hard-float' and reports app 197,808 B (25.7 %), RAM 72,904 B, fe 5,144 B and CMSIS/other 8,260 B. All of these were measured on the build without FPU/CMSIS described in F02. The real configuration is 354,584 B (46.06 %), with RAM 80,656 B, cmsis-dsp about 83 K and cmsis-nn about 58 K. The design-risk-1 sum ('our app 193.2 K ... about 350 K, under half the slot') is therefore wrong: the CPU app alone is about 355 K, and with Neutron plus the stand-in model the total is about 0.5 MB. It still fits. The file also omits the git commit and firmware version that the plan's Global Constraints require.

Reproduce: `grep -E 'FLASH|RAM' build/logs/build-frdm-mcuboot-next.log` shows 354,584 B / 80,656 B for the same source. A pristine scratch build by reviewer E (`west build -p always --sysbuild ... -DEXTRA_CONF_FILE=mcuboot.conf`) gives the same 354,584 B.

**F04. smp.sh upgrade never marks the uploaded image for test, so the M3 swap never starts**  
Where: `scripts/smp.sh:26`, `scripts/smp.sh:4`, `tests/board/test_m3_upgrade.py:66`, `tests/board/test_m3_upgrade.py:83`, `tests/board/kwsboard.py:272`, `.venv/lib/python3.12/site-packages/smpmgr/main.py:243`  
Sources: A3-02, C-03, E-04. Action: fix (failing test first).

smp.sh runs `smpmgr upgrade <img>` with the default slot 0. In smpmgr 0.20.2 the ImageStatesWrite (test) request is sent only when `slot != 0 or confirm`, but the reset is always sent. Zephyr img_mgmt (one updatable image, no DIRECT_UPLOAD) writes the image to the secondary slot and never sets it pending on upload; only state-write does that. So the board resets, MCUboot sees no swap request, and 0.1.0 boots again. test_upgrade_and_revert (Review Focus 5) fails at `v['fw'] == NEXT` because of the host script, and the revert demo never runs. The script header claims it marks the image for test.

Reproduce: Read smpmgr/main.py:240-300 (I checked: the state write sits inside `if slot != 0 or confirm`, and ResetWrite follows unconditionally) and zephyr_img_mgmt.c:282-330 (the slot argument is ignored, so the image is auto-placed in slot 1). On the board, `bash scripts/smp.sh upgrade build/app-frdm-mcuboot-next` leaves the banner at fw=0.1.0, and `smp.sh state` shows slot 1 without pending.

**F05. Banner slot= prints the flash-area ID, which is always 1**  
Where: `app/src/version.c:25`, `tests/board/test_m0_boot.py:31`, `tests/board/test_m3_upgrade.py:58`, `docs/plan.md:135`  
Sources: A3-03. Action: fix (failing test first).

kws_running_slot() returns boot_fetch_active_slot(). Outside the RAM-load modes, that function returns DT_PARTITION_ID of the chosen code partition, which is a flash-area ID: boot_partition is 0 and slot0_partition is 1. Every MCUboot image therefore prints slot=1 in every state, which contradicts the contract `slot=<0|1>`. test_banner and test_upgrade_and_revert assert slot == 0, so M0 and M3 fail on the board with a correct image, and the Task 12 'per reboot: slot' record would be meaningless.

Reproduce: `arm-zephyr-eabi-objdump -d build/app-frdm-mcuboot-next/app/zephyr/zephyr.elf --disassemble=boot_fetch_active_slot` gives `movs r0, #1; bx lr` (I re-checked it). On the board the banner reads `slot=1`, and test_banner fails at `v["slot"] == 0`.

**F06. Board harness reads the KWS V/U lines of the old slot-0 image, printed while flashing**  
Where: `tests/board/kwsboard.py:284`, `tests/board/kwsboard.py:287`, `tests/board/kwsboard.py:114`, `tests/board/test_m0_boot.py:24`, `tests/board/test_m0_boot.py:54`, `tests/board/test_m3_upgrade.py:58`, `scripts/flash.sh:57`  
Sources: K-01. Action: fix (failing test first).

BoardTarget.boot() opens the console and clears its input before running flash.sh. West then flashes the sysbuild domains in the order mcuboot, then app, and the pyocd runner resets after each programming step (no --no-reset). With --flash-clip there is one more reset before that. After the MCUboot step the board boots whatever image is still in image-0 and prints its KWS V (and possibly KWS U) line into the open console. Console.banner() and selftest() return the first match, so after any M3 run (image-0 holding 0.1.1) a rerun of m0 or m3 checks the previous image. That can fail correctly flashed images, and it can pass when the new image never boots, including reading a stale self-test verdict.

Reproduce: After an M3 run, run `bash scripts/board-test.sh m0 -m m0`. The log shows 'KWS V fw=0.1.1' (stale, printed after the MCUboot step) before 'KWS V fw=0.1.0', and test_banner fails `v['fw'] == VERSION`. In the code: kwsboard.py:284-287 does attach() and then flash(); domains.yaml flash_order is [mcuboot, app]; runners/pyocd.py builds `pyocd flash` without --no-reset.

### Important (19)

**F07. MFCC column phase follows the push count, not seq: windows shift 10 ms after odd holes over 100 frames, restarts or an odd first seq**  
Where: `app/src/consumer.c:229`, `app/src/consumer.c:274`, `lib/kwscore/src/features.c:141`, `lib/kwscore/src/sched.c:21`, `lib/kwscore/src/sched.c:35`, `lib/kwscore/src/sched.c:47`, `lib/kwscore/include/kws/sched.h:48`, `scripts/qemu_stream.py:76`, `tests/kwscore/sched/src/main.c:217`, `docs/plan.md:88`  
Sources: A1-01, A2-02, A4-02, B-01. Action: fix (failing test first).

kws_fe_push emits a column every 320 samples pushed since kws_fe_init, i.e. every 2 frames. Window boundaries follow seq (seq%10==9). The two stay aligned only while the push count has the same parity as seq. Three cases break that. (a) handle_frame fills at most 100 silence frames while sched advances by the full hole, so an odd hole of more than 100 frames flips the parity; `kws inject` of about 2 s produces such holes on the timer path. (b) A stream restart resets sched but not fe/fring, so a restart after an odd-length session starts misaligned. (c) An odd first seq starts misaligned. In each case every later window's newest column ends at seq 10w+98 while the R line says seq=10w+99 gap=0, until reboot. This breaks Design decision 2 / Review Focus 2 ('windows stay time-aligned'). Every test uses even-length sessions and short holes, so none catches it.

Reproduce: QEMU stream build (reviewer A1 exp_stream.py): S0 seqs 0..599 gives F diff 0. S1, restart with 0..499 and 601..1199 (hole 101), gives F diff 27 and score diff 99. S2, restart after S1's 1199 pushes, gives 2 label mismatches. Timer path: `kws inject 1500` then `kws inject 0` puts `kws features` 368/490 values off expected_features.csv. Pure models (A4 align.py, B phase_model.py) agree: hole 101 or 151 misaligns, 100 or 150 does not.

**F08. kws stats/reset are not serviced until the ring drains, so they starve under overload**  
Where: `app/src/consumer.c:254`, `app/src/consumer.c:265`, `app/src/consumer.c:212`, `app/src/shell_cmds.c:17`, `tests/board/kwsboard.py:148`, `docs/plan.md:412`  
Sources: A1-03, A2-03, C-08. Action: fix (failing test first).

CTL_STATS and CTL_RESET are read only at the top of the outer loop, and the inner `while (peek)` loop exits only when the ring is empty. Under sustained overload the policy runs a window whenever backlog <= 10 and each run refills the ring, so the ring never empties. A requested S line is withheld until the overload ends. `kws reset` prints 'kws: counters reset' at once but takes effect only after recovery, wiping that overload's counts. This is exactly the buffer-state instrumentation the on-board overload debugging episode needs (design 2.6). No test sends `kws reset`.

Reproduce: QEMU timer build: `kws inject 250`, then `kws reset`, then `kws stats`. For 60 s only periodic S lines appear, with drop growing from 63 to 13869. The requested S line arrives only after `kws inject 0`, as rx=0 ... run=0 (review-A1 exp-b.log). In the existing build/board-selftest/m2/...-test_slow_consumer-250.log the request at line 342 is answered at line 375, after inject 0.

**F09. kwshost check reports gap-run windows and restarts as misaligned and fails correct logs**  
Where: `host/kwshost/seqcheck.py:76`, `host/kwshost/cli.py:80`, `host/kwshost/compare.py:51`, `host/tests/test_seqcheck.py:23`, `app/src/consumer.c:238`, `lib/kwscore/src/sched.c:65`, `tests/board/kwsboard.py:63`  
Sources: A1-02, A2-01, A4-03, B-02. Action: fix (failing test first).

The firmware runs the newest window that closed inside a hole on the first frame after the hole (sched.h: 'only the newest window can still run'). Its R line carries that frame's seq (e.g. w=40 seq=502 gap=1), which is off the 10w+99 grid. A restart or reboot steps seq backwards (2^32 mod 10 = 6). check_windows counts every step that is not a multiple of the stride as misaligned, and cmd_check fails on any. So the Task 10 tool prints CHECK FAILED on the qemu-stream reference run, on every log with ring drops or transport loss (2x stress, slow consumer, the debug episode) and on every log spanning a reset. Its skipped count is also wrong. compare.py already exempts gap windows; the unit test's gap window sits on the grid, so the test misses this.

Reproduce: `PYTHONPATH=host .venv/bin/python -m kwshost check --log build/logs/qemu-stream.log` gives windows=158 misaligned=3 CHECK FAILED, on the run plan.md:312 reports as passing (reproduced in verification). On build/board-selftest/m2/...-test_slow_consumer-250.log it gives misaligned=297; all 189 off-grid lines have gap=1.

**F10. The rule 'lost >= drop once lvl == 0' is false on the stream path and fails correct logs**  
Where: `host/kwshost/seqcheck.py:90`, `scripts/qemu_stream.py:110`, `host/tests/test_seqcheck.py:39`, `lib/kwscore/src/sched.c:21`, `lib/kwscore/src/ring.c:56`  
Sources: A2-04, A4-08. Action: fix (failing test first).

check_accounting reports an error whenever lvl == 0 and lost < drop, and qemu_stream.py requires lost == drop. On the stream path, drops just before the host stops have no later frame of the same stream to reveal the hole. Drops before the first frame of a new session vanish too, because the restart branch counts no missing frames. The device counters are correct, but `kwshost check` and qemu-stream report accounting errors. The likely trigger is the overload episode on path 2 (inject active while the sender stops or restarts). The host unit test encodes the wrong rule.

Reproduce: Model (review-A2 model.py): stream at 1x, inject 400, host sends 1000 frames and stops. Result: S rx=1000 proc=673 drop=327 lvl=0 lost=326, and check_accounting reports 'lost 326 < drop 327'. This happens for 37/60 session lengths at 1x and 59/60 at 2x.

**F11. The accounting invariant is coded four times with diverging lost/drop rules**  
Where: `tests/board/checks.py:21`, `host/kwshost/seqcheck.py:90`, `tests/app/test_pipeline.py:25`, `scripts/qemu_stream.py:110`, `tests/board/test_m2_realtime.py:74`, `tests/board/test_m1_input.py:78`, `host/kwshost/cli.py:75`  
Sources: B-03, E-12. Action: fix (failing test first).

seqcheck.check_accounting (kwshost check) rejects lost < drop at lvl == 0 but accepts lost > drop. tests/board checks.invariants rejects lost > drop but never lost < drop, and ignores lvl. test_pipeline and qemu_stream each have their own rules. The board milestone tests use only checks.invariants, so firmware whose ring drops never turn into sequence holes would pass test_slow_consumer and test_stream_2x while `kwshost check` fails on the same log, and the reverse holds for lost > drop. kwshost check therefore never flags holes that are not ring drops on the timer path. check_sequence is called by no tool.

Reproduce: review-B invariants_diff.py: S {rx 6000, proc 5960, drop 40, lvl 0, lost 0} gives invariants() → [] but seqcheck → error. With lost 55 the results swap. A timer-path log with lost=50 drop=0 lvl=0 gives 'CHECK OK' (review-E holes.log).

**F12. Warm-up boundaries inside a gap are counted as skipped windows**  
Where: `lib/kwscore/src/sched.c:66`, `lib/kwscore/src/sched.c:62`, `tests/kwscore/sched/src/main.c:302`, `tests/app/test_pipeline.py:20`  
Sources: A1-05. Action: fix (failing test first).

Once the silence fill brings clock up to window, decide() adds boundaries-1 to win_skip. Some of those boundaries belong to windows that would start before the stream's first frame (negative w); sched.h says warm-up boundaries are INGEST, not skips. win_skip then stays too high for the rest of the run, and run+skip no longer equals (proc+lost)/10-9. It is reachable on the stream path with transport loss or ring drops in the first second after a (re)start. test_stats_invariant uses the same clock>=window definition, so it cannot catch this.

Reproduce: kws_sched_init(10,100,10), feed seqs 0..49, then seq 129: boundaries=8, RUN, win_skip=7. Only 3 windows exist that could have been skipped. Reviewer A1 reproduced it with a Python model, and verification compiled the real sched.c and got the same numbers.

**F13. Stream-path absolute timestamps lose 28.6 s cycle-counter wraps while the consumer idles**  
Where: `app/src/consumer.c:46`, `app/src/consumer.c:50`, `app/src/consumer.c:252`, `app/src/consumer.c:209`, `app/src/consumer.c:210`  
Sources: A1-04, B-04. Action: fix (failing test first).

now64() extends k_cycle_get_32() by at most one wrap per call, and it is called only when the consumer wakes. On the stream path the consumer blocks in K_FOREVER before the first session and between sessions, and the counter wraps every 28.63 s at 150 MHz. Every idle period longer than that loses k×28.63 s, so the R-line t_last/t_res values (µs since boot, which the debug episode correlates) are wrong. Latency, inf_us and miss are differences and stay correct. The board already has CONFIG_TIMER_HAS_64BIT_CYCLE_COUNTER=y. The comment 'called at least every frame' is false for this path.

Reproduce: frdm-stream image: boot, wait 60 s, then `kwshost send`. The first R line has t_res of about 2.7 s plus stream time instead of about 60 s. A Python model of now64 (verification) gives 11.37 s for a first call at 40 s.

**F14. Banner git= is frozen at the first build of a directory and never says -dirty**  
Where: `app/src/version.c:34`, `app/CMakeLists.txt:18`, `external/zephyr/CMakeLists.txt:720`, `external/zephyr/cmake/modules/git.cmake:74`, `host/kwshost/cli.py:108`, `tests/board/test_m0_boot.py:25`  
Sources: A3-05, D-03, E-03. Action: fix (failing test first).

git= is APP_BUILD_VERSION from Zephyr's app_version.h. That file is regenerated only when app/VERSION or Zephyr's own .git/index changes; the app sets no APP_VERSION_DEPENDS. describe runs without --dirty. Under build.sh's -p auto the sha stays at the first build, and images built from uncommitted work report the parent commit. The KWS V line is the provenance that `kwshost report` copies into docs/results, as the Global Constraints require. test_m0's optional '-dirty' can never match.

Reproduce: app_version.h in build/app-frdm-mcuboot says be2cb6732e04 (the Task 1 commit), but its ELF contains the Task 12 SMP code. The 14:46 QEMU self-test log printed git=d1b8e3ddfb01, four commits behind HEAD.

**F15. A first board run can test an unprogrammed audio partition: STATUS omits --flash-clip and nothing identifies the clip**  
Where: `STATUS.md:2`, `tests/board/conftest.py:37`, `tests/board/kwsboard.py:237`, `tests/board/kwsboard.py:287`, `app/src/clip.c:21`, `app/src/version.c:33`, `app/src/selftest.c:66`, `docs/plan.md:68`  
Sources: E-05, K-04, C-09. Action: fix (failing test first).

STATUS tells the next run to start M0-M4 with `bash scripts/board-test.sh all`. The harness programs 0x194000 only with --flash-clip (default off), and `west flash` never writes it. The firmware reads the partition without any check, and the KWS V line carries no clip identity. On a fresh board, or after clip.bin is regenerated, every timer-path label check and the self-test run on erased or stale audio, and the failures look like model or FPU faults. The claimed reboot loop does not happen: a probe-flashed image has UNSET trailer magic, which boot_is_img_confirmed() treats as confirmed, so act=none.

Reproduce: Fresh board, run `bash scripts/board-test.sh all` exactly as STATUS says. flash.sh runs without --clip, and test_first_results fails with label mismatches. `grep -ri 'crc\|sha' app/src/clip.c app/src/version.c` finds no clip identity.

**F16. VCOM auto-detection is case-sensitive while board-detect.sh is not**  
Where: `tests/board/conftest.py:23`, `tests/board/conftest.py:79`, `tests/board/conftest.py:81`, `tests/board/kwsboard.py:47`, `scripts/smp.sh:16`, `scripts/board-detect.sh:24`  
Sources: K-02. Action: fix (failing test first).

`--port auto` and smp.sh look for the console with the case-sensitive glob '*MCU-Link*-if0[0-9]*', but board-detect.sh decides READY with `grep -i mcu-link`. If MCU-Link reports 'MCU-LINK' (as NXP firmware is believed to), board-detect prints READY while every board test skips ('no MCU-Link VCOM tty'), pytest exits 0, and smp.sh exits 'no MCU-Link VCOM'. Even if the real name matches, the two detectors disagree by construction.

Reproduce: `python3 -c "import fnmatch,re;n='usb-NXP_Semiconductors_MCU-LINK_FRDM-MCXN947__r0E7__CMSIS-DAP_V3.128_X-if02';print(fnmatch.fnmatchcase(n,'*MCU-Link*-if0[0-9]*'),bool(re.search('mcu-link',n,re.I)))"` prints False True. The actual iProduct string still has to be confirmed on the board.

**F17. kwshost send/throughput hard-code 1 Mbaud and need a WAV, but the VCOM fallback runs at 921600 Bd**  
Where: `host/kwshost/cli.py:39`, `host/kwshost/cli.py:22`, `app/boards/frdm_mcxn947_mcxn947_cpu0_stream_vcom.overlay:3`, `app/stream_vcom.conf:2`, `docs/plan.md:342`, `docs/plan.md:359`, `tests/board/test_m1_input.py:50`  
Sources: A4-04, E-06. Action: fix (failing test first).

_open_port() always opens the port at 1,000,000 Bd, and the CLI has no --baud. The MCU-Link VCOM is a CDC-to-UART bridge that follows the host's line coding, and the VCOM stream image runs LPUART4 at 921600. The documented fallback ('use kwshost send on the console port by hand') would therefore drive the board 8.5 % fast, so frames arrive as rx_bad. The Task 9 baud sweep cannot be done with this tool. `send` also requires a WAV, and the repo ships only raw clip.bin. CDC ACM ignores the baud, which is why the tests never noticed.

Reproduce: `grep -n baudrate host/kwshost/cli.py` finds only 1_000_000. `python -m kwshost send --baud 921600 ...` gives an argparse error. On the board, frdm-stream-vcom with `kwshost send` gives rx=0 and a growing rx_bad.

**F18. Sched tests never drop a frame, so lost_seq for real ring drops and long holes is untested**  
Where: `tests/kwscore/sched/src/main.c:284`, `tests/kwscore/sched/src/main.c:213`, `tests/kwscore/sched/src/main.c:262`, `tests/kwscore/sched/src/main.c:182`, `tests/kwscore/sched/src/main.c:45`, `tests/kwscore/ring/src/main.c:169`, `tests/app/test_pipeline.py:80`  
Sources: C-01, A2-06, C-08. Action: test.

Review Focus 2 says lost_seq must equal the hole size. test_gap_counts uses holes of 4 and 2 frames only. test_gap_boundaries_count_as_skips makes a 35-frame hole but asserts only v.missing. test_skip_then_recover uses a 64-slot ring (the app uses 32) with 300 ms inference, so drop=0, lost=0, and 'every ring drop shows up as a sequence hole' compares 0 == 0. The QEMU app test never makes a hole longer than one stride. A clamp mutant `lost_seq += min(missing, stride)` passes every sched and app test. test_invariant_random also logs no seed.

Reproduce: `grep -h 'sim:' build/twister-ci/*/zephyr_gnu/tests/kwscore/sched/*/handler.log` gives drop=0 lost=0 max_backlog_p2=0. The mutant at sched.c:38 passes kws.core.sched and kws.app.pipeline (reviewer C, confirmed in verification).

**F19. C wire tests never reject a wrong magic, and an n/length mismatch is untested in both languages**  
Where: `tests/kwscore/wire/src/main.c:113`, `lib/kwscore/src/frame_wire.c:112`, `lib/kwscore/src/frame_wire.c:117`, `host/tests/test_frame.py:49`  
Sources: C-05. Action: test.

Review Focus 4 requires decoding to reject a wrong magic. The C test_errors corrupts only the version byte. The garbage in the resync tests is rejected by the COBS and size checks before magic is checked, and they only assert bad >= 2. So the magic check in the decoder that runs on the device is untested; only the Python mirror covers it. A frame whose n field disagrees with its length (-EMSGSIZE) is tested in neither C nor Python.

Reproduce: Change frame_wire.c:112 to `if (raw[2] != KWS_WIRE_VERSION)` and run `west twister -T tests/kwscore/wire -p mps2/an521/cpu0`: all 6 tests pass (reproduced by reviewer C and in verification).

**F20. Board logs are named by date and appended, so same-day reruns corrupt check and report**  
Where: `tests/board/kwsboard.py:63`, `tests/board/conftest.py:66`, `tests/board/conftest.py:116`, `docs/plan.md:322`  
Sources: D-09. Action: fix (failing test first).

Every test logs to <results>/<mN>/<YYYY-MM-DD>-<test>.log, opened in append mode. A same-day rerun, which is normal during bring-up and the debug episode, concatenates several boots into one file. kwshost check then fails (backward seq steps), and kwshost report pools latency P50/P99 across runs. Tasks 10 and 11 use exactly these tools on these logs. The pytest verdicts themselves work on in-memory lines and are unaffected.

Reproduce: build/board-selftest/m2/2026-11-25-test_inference_and_latency.log holds 5 KWS V lines. kwshost check on it gives windows=400 misaligned=3 CHECK FAILED, although each run reads 100 windows.

**F21. The '*.log' ignore rule silently keeps the board evidence logs under docs/results out of git**  
Where: `.gitignore:11`, `tests/board/conftest.py:64`, `tests/board/conftest.py:116`, `docs/plan.md:322`, `docs/plan.md:331`, external portfolio design specification, `docs/design.md:94`  
Sources: D-12, E-09. Action: reproducibility fix.

Design §6 (binding) says results and logs go into docs/results/, and the harness writes the board console logs to docs/results/<mN>/*.log. The repo-wide '*.log' pattern ignores them with no negation, so the planned `git add docs/results` in Tasks 9-13 skips every milestone log without a warning. The evidence behind the board numbers would never reach the repository.

Reproduce: After a board run, `git status docs/results` lists no *.log. `git add docs/results/m0/<file>.log` refuses with 'paths are ignored by one of your .gitignore files'.

**F22. ml tests fail from a clean checkout because they read git-ignored build/ml artefacts, so ci.sh all stops**  
Where: `ml/tests/test_model.py:72`, `ml/tests/test_model.py:84`, `ml/tests/test_model.py:56`, `scripts/ci.sh:34`, `scripts/ci.sh:52`, `docs/plan.md:258`  
Sources: C-06, D-05. Action: test.

test_known_clip_artifacts is guarded only by the tracked clip.bin, but then reads build/ml/dscnn_int8.tflite and quant.json, which are git-ignored training outputs. On a clean checkout `scripts/ci.sh ml` fails, and `ci.sh all` (set -e) stops before board-selftest. Meanwhile test_trained_artifact_matches_export, the only check of model.sha256 and the shipped op set, skips silently. The committed model is fully contained in app/model/model_data.c (bytes) and labels.h (quantisation), so the tests could verify it from those files.

Reproduce: Make a git-archive copy of HEAD, then `cd <copy>/ml && ml/.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_model.py -k 'known_clip or trained_artifact'`. Result: 1 failed (FileNotFoundError build/ml/dscnn_int8.tflite), 1 skipped (reviewers C and D).

**F23. Dataset download and checksum check exist only in the docs, not in code**  
Where: `ml/kws/data.py:32`, `ml/kws/data.py:22`, `docs/plan.md:246`, `docs/versions.md:25`, `docs/results/model.md:38`, `scripts/setup-tools.sh:67`, `ml/tests/test_features.py:61`  
Sources: D-07, E-08. Action: reproducibility fix.

Task 5 is ticked 'Download the dataset with checksum into data/', and versions.md records both archive sha256 values. Yet no script or module downloads, verifies or extracts Speech Commands. have_data() only checks that the directories exist, so a truncated extraction is used silently. The model.md Reproduce block starts at kws.train, which fails on a clean checkout, and the 200-clip C-vs-Python test silently skips when data/ is absent. The archives in data/dl/ were placed by hand.

Reproduce: `git grep -n -E 'speech_commands.*tar|urlretrieve|sha256sum' -- ml scripts` finds nothing. On a fresh checkout `uv run --directory ml python -m kws.train` raises FileNotFoundError on data/speech_commands_v0.02/validation_list.txt.

**F24. The committed model cannot be regenerated, and the Reproduce block lists only part of the chain**  
Where: `ml/kws/train.py:30`, `docs/results/model.md:38`, `ml/kws/evaluate.py:122`, `ml/kws/clip.py:62`, `ml/kws/ref_features.py:3`  
Sources: D-06. Action: docs.

Training seeds Keras but never enables op determinism, and the GPU kernels are nondeterministic, so two same-seed runs give different weights and accuracies. The model sha and the reported accuracies cannot be reproduced. Everything downstream depends on the model: labels.h, model_data.c, clip.bin (clip.py picks utterances the model classifies correctly), clip_timeline.csv, expected_results.csv and expected_features.csv. model.md's Reproduce block lists only train, quantize and evaluate; export, clip and ref_features are missing, and ref_features documents a different invocation. Nothing says that model_data.c is the root artefact.

Reproduce: Two runs of `python -m kws.train --epochs 2` with the same feature cache (review-D determinism.sh) give weight sha e82497ba... and 13566004..., and test_acc 0.91840 and 0.92474. `grep -rn enable_op_determinism ml/` finds nothing.

**F25. The GitHub workflow drifted from ci.sh: SDK too old for Zephyr v4.5, twister only, qemu-stream run nowhere**  
Where: `.github/workflows/ci.yml:6`, `.github/workflows/ci.yml:15`, `.github/workflows/ci.yml:8`, `scripts/ci.sh:46`, `STATUS.md:2`, `scripts/qemu_stream.py:1`, `external/zephyr/cmake/modules/FindHostTools.cmake:46`  
Sources: B-05, C-07, D-04. Action: reproducibility fix.

ci.yml runs twister in ghcr.io/zephyrproject-rtos/ci:v0.28.4, whose image config sets ZSDK_VERSION=0.17.4. Zephyr v4.5.0 requires SDK >= 1.0 (find_package(Zephyr-sdk 1.0), REQUIRED as a fallback), and its own CI uses v0.29.4. So every scenario would fail at configure. The workflow also skips the host, ml and board-selftest steps that ci.sh runs. scripts/qemu-stream.sh, the only check of stream restart, rx_bad and garbage handling inside the app, is in neither the workflow nor ci.sh. No git remote is configured, so the workflow has never run; the external portfolio design specification (docs/design.md:50) places CI on the build host, so 'CI green' in STATUS means ci.sh.

Reproduce: Compare ci.yml:15-19 with ci.sh:46-51. The registry image config sets ZSDK_VERSION=0.17.4. external/zephyr/.github/workflows/twister.yaml uses ci-repo-cache:v0.29.4.20260912.

### Minor (24)

**F26. `kws features` prints about 1.5 KB from the inference thread, so the dumped window always misses its deadline**  
Where: `app/src/consumer.c:177`, `app/src/consumer.c:161`, `app/src/report.c:20`  
Sources: A1-06, B-07, A2-09. Action: fix (failing test first).

dump_features() calls printk for 490 values inside run_window, before t0, on the priority-2 consumer. The board console is polled (uart_poll_out busy-waits on TDRE) at 115200 Bd, so the dump blocks for about 130 ms, longer than the 100 ms deadline. The dumped window then reports miss=1 with latency inflated by about 130 ms, win_miss increments, and the backlog grows by about 13 frames. With CONFIG_PRINTK_SYNC unset the dump can also interleave with a report-thread line. The instrument disturbs the path it is meant to inspect; QEMU's instant UART hides this.

Reproduce: On the board at 115200 Bd, send `kws features`. The R line of the dumped window shows miss=1 and t_res-t_last of about inference + 130 ms. An F line is about 1527 chars (review-A1 exp-a.log), i.e. about 133 ms.

**F27. No test computes the overload recovery time that Task 11 and Review Focus 3 require**  
Where: `tests/board/test_m2_realtime.py:61`, `tests/board/test_m2_realtime.py:63`, `tests/kwscore/sched/src/main.c:222`, `docs/plan.md:161`, `docs/plan.md:375`  
Sources: A2-05, C-04. Action: test.

test_slow_consumer only waits for an S line with lvl <= 10 and unchanged miss/drop, then notes the dicts. It computes no time. The data already exists: R lines carry device µs t_res, a per-window miss flag and inf_us (which includes the injected delay, so the first R line with a normal inf_us marks in device time when inject 0 took effect). The harness has to derive the number. Severity is Minor after verification, because no device instrumentation is missing.

Reproduce: In build/board-selftest/m2/2026-11-25-test_slow_consumer-50.log, '> kws inject 0' and 'recovered' fall in the same second and no duration is recorded. `grep -rn recover tests/` shows no elapsed-time computation.

**F28. The M3 harness cannot record reboot recovery time, and the As-built note overclaims**  
Where: `tests/board/test_m3_upgrade.py:52`, `tests/board/kwsboard.py:84`, `tests/board/kwsboard.py:70`, `docs/plan.md:385`, `docs/plan.md:389`  
Sources: K-03. Action: test.

Design M3 asks for the running version and recovery time of every reboot. test_upgrade_and_revert checks only versions and verdicts. Console lines carry no host timestamp, notes have 1 s resolution, and device t_res excludes the MCUboot swap time, so recovery cannot be derived from the logs afterwards. Reset-during-upgrade is an unchecked Task 12 box (board work), but plan.md:389 says only on-board runs remain.

Reproduce: `grep -n 'monotonic\|elapsed' tests/board/test_m3_upgrade.py` finds nothing. kwsboard.py:84 writes `line + "\n"` with no time.

**F29. kwshost throughput passes at 33,900 B/s instead of the required 64,000 B/s, and its docstring advertises a missing --console**  
Where: `host/kwshost/cli.py:66`, `host/kwshost/cli.py:68`, `host/kwshost/cli.py:4`, `host/kwshost/cli.py:143`, `docs/plan.md:359`, external portfolio design specification, `docs/design.md:66`  
Sources: A4-05, E-17. Action: fix (failing test first).

cmd_throughput uses need = MAX_WIRE*100 = 33,900 B/s (1x) and exits 0 at that rate. The binding threshold is a measured rate of at least 64,000 B/s (design §5, Task 9), so any rate between 33,900 and 64,000 B/s prints 'headroom > 1x' and exits 0. The docstring advertises `[--console ...]`, which argparse rejects.

Reproduce: In the code, cli.py:66-68 sets need=33900 and returns 0 when rate >= need. `main(['throughput','--port','/dev/null','--console','/dev/null'])` fails with 'unrecognized arguments' (review-E).

**F30. The Python wire mirror buffers 339 B and classifies rejects differently from C**  
Where: `host/kwshost/frame.py:131`, `host/kwshost/frame.py:104`, `lib/kwscore/src/frame_wire.c:58`, `lib/kwscore/include/kws/frame_wire.h:55`, `tests/kwscore/wire/src/main.c:101`, `host/tests/test_frame.py:49`  
Sources: A4-07, C-08. Action: fix (failing test first).

Encoded bytes and decoded frames match exactly between C and Python. The reject classes do not. C buffers KWS_WIRE_MAX_COBS = 338 bytes and stops at its 336-byte raw cap with -EMSGSIZE before checking magic. Python buffers MAX_WIRE = 339 (which counts the delimiter) and decodes fully before classifying. A 339-byte block is therefore 'overrun' in C but 'cobs'/'size' in Python, and there are 484 class differences in a fuzz run. Python has no overflow, version or n>160 test.

Reproduce: Feed b'\x11'*339 + b'\x00' to frame.StreamDecoder: stats size or cobs increments, while C kws_wire_rx_feed counts overrun. review-A4 wirecmp.py: bytes and frames FAILS 0, class diffs {(size,cobs):472,(size,proto):12}.

**F31. kwshost check and the M1 board tests validate only the last S line**  
Where: `host/kwshost/cli.py:82`, `tests/board/test_m1_input.py:17`, `tests/board/test_m1_input.py:54`, `docs/plan.md:365`  
Sources: C-02. Action: fix (failing test first).

cmd_check runs check_accounting on log.s[-1], and test_timer_path/test_stream_path check only the final `kws stats` reply, ignoring the roughly 600 periodic S lines. The ring identity is preserved by every ring operation, so a violation persists until `kws reset`. Checking the last line therefore misses only violations masked by a later reset, which is why verification rated this Minor. Checking every line is cheap and points at the first bad one.

Reproduce: A log with an inconsistent mid-run S line followed by a consistent final one gives 'CHECK OK' (review-C check-mid.log).

**F32. KWS lines are parsed in five places; kwshost report drops S fields and counts KWS E lines as malformed**  
Where: `host/kwshost/cli.py:116`, `app/src/report.c:30`, `host/kwshost/results.py:13`, `host/kwshost/compare.py:18`, `tests/board/kwsboard.py:29`, `tests/app/conftest.py:25`, `scripts/qemu_stream.py:91`, `docs/plan.md:137`  
Sources: B-08. Action: refactor.

The lines report.c prints are parsed by results.parse_line, compare.R_RE, kwsboard.kv (which turns an all-digit sha into an int; test_m0 works around that with str()), tests/app parse_s and qemu_stream's inline regex. The S field list has already drifted: `kwshost report` (the docs/results table generator) omits rx_bad, rx_ovr, old, rst and rep_lost. 'KWS E infer failed' is counted as malformed and does not fail `kwshost check`. The C/Python wire codec and the generated tables are deliberate mirrors and stay.

Reproduce: `kwshost report --log build/logs/qemu-stream.log` prints an S table with no rx_bad, rst or rep_lost columns. parse_line('KWS E infer failed seq=5') raises ValueError and is counted as malformed.

**F33. The plan's Interfaces and device-line contract no longer match the code**  
Where: `docs/plan.md:105`, `docs/plan.md:113`, `docs/plan.md:116`, `docs/plan.md:126`, `docs/plan.md:133`, `docs/plan.md:135`, `docs/plan.md:137`, `docs/plan.md:150`, `docs/plan.md:392`, `lib/kwscore/include/kws/ring.h:66`, `lib/kwscore/include/kws/sched.h:79`, `app/src/report.c:30`, `app/src/version.c:33`, `app/src/selftest.c:6`, `app/src/consumer.c:112`, `app/src/consumer.c:188`  
Sources: A2-10, B-16, E-10, A2-07, A2-09, A3-06. Action: docs.

The binding Interfaces block still shows the old sched API: init without window, uint32 on_frame, decide(s, backlog), and kws_stats with rx/drop_ring/ring_hwm. It still says produce_begin counts the drop, and it shows n=160 without -EILSEQ. The device-line table lacks slot=-1/img=none, rep_lost, the meaning of proc (frames released from the ring, including old discards, so accepted = proc - old), the gap-run R-line semantics, the fact that inf_us includes the `kws inject` delay, the U line act values confirm_failed/unconfirmed and the F/E lines. It also claims output moves to CDC (the console stays on the VCOM) and gives a 328 B slot (real: 332 B). The Task 14 guide is to be written against this contract.

Reproduce: Compare docs/plan.md:99-152 with ring.h, sched.h, frame_wire.h, the printk strings in report.c/version.c/selftest.c/consumer.c, and the stream_cdc overlay comment.

**F34. As-built notes, test references and how-to comments have drifted**  
Where: `docs/plan.md:339`, `docs/plan.md:338`, `docs/plan.md:311`, `docs/plan.md:159`, `docs/plan.md:215`, `docs/results/footprint.md:22`, `lib/kwscore/src/features.c:14`, `ml/kws/features.py:93`, `ml/kws/ref_features.py:3`, `app/CMakeLists.txt:14`  
Sources: C-09, D-15, E-11. Action: docs.

The drift: board-selftest is '9 passed' in the plan but 10 now; 'm3 skips until Task 12'; qemu-stream 'streams the clip twice' (actually 1.5 clips); Review Focus 2/Task 3 cite test_gap_counts for 'lost 5, gap=1', which it does not check; footprint says the arena is re-read in Task 8 (host-only); features.c's #error points at features.py, which has no entry point; ref_features documents `.venv/bin/python` instead of `uv run --directory ml`; app/CMakeLists.txt hard-codes ../external/zephyr/VERSION instead of ${ZEPHYR_BASE}/VERSION.

Reproduce: `tail -1 build/logs/board-ci-selftest.log` gives 10 passed, 4 skipped. scripts/qemu_stream.py:80 has max_frames=600. tests/kwscore/sched/src/main.c:38-60.

**F35. README is a placeholder without the reused-vs-ours split; README and STATUS claim an NPU build that does not exist**  
Where: `README.md:3`, `README.md:5`, `STATUS.md:3`, `docs/plan.md:74`, `docs/plan.md:415`, external portfolio design specification, `docs/design.md:45`, `tests/board/test_m4_npu.py:24`, `scripts/build.sh:3`  
Sources: E-07, E-16. Action: docs.

Design §3 and §6 require the README's first screen to show what is reused and what is designed here, and plan.md:74 says the decisions are 'listed in the README'. No plan task ever edits the README. STATUS says M4 is 'limited to the prepared NPU build', but there is no app NPU build: build.sh has no NPU target, there is no Neutron Kconfig or op registration, and the only Neutron build is the upstream sample. The README tagline lists Neutron NPU as part of the firmware (design anti-goal: no claims beyond the repo).

Reproduce: `cat README.md` (6 lines). `grep -rni 'neutron\|npu' app scripts/build.sh` finds nothing.

**F36. model.md rounds 99.9993 % to 'equal 100.00 %', and its GPU commands lack flock**  
Where: `docs/results/model.md:15`, `docs/results/model.md:41`, `docs/results/model.md:42`, `ml/kws/evaluate.py:85`, `ml/kws/evaluate.py:103`  
Sources: E-13. Action: docs.

fe_q_exact is 0.9999933, i.e. 16 of 2,396,100 INT8 values differ, but the %.2f format prints it as 'equal 100.00 %'. The generated Reproduce lines run kws.quantize and kws.evaluate (both create GPU:0) without `flock /var/tmp/rtx4090.lock`, which breaks the shared-GPU rule for anyone who copies them.

Reproduce: build/ml/eval.json has fe_q_exact 0.9999933. `grep -c GPU:0 build/logs/t5-quant.log build/logs/t5-eval.log` gives 1 and 1.

**F37. Stride, window and ring-slot constants are hard-coded across Python, and the hwm check is vacuous**  
Where: `host/kwshost/compare.py:56`, `tests/app/test_pipeline.py:20`, `tests/app/test_pipeline.py:65`, `tests/board/test_m1_input.py:21`, `tests/board/checks.py:9`, `tests/board/test_m2_realtime.py:38`, `ml/kws/clip.py:30`, `ml/kws/ref_features.py:19`, `app/src/kws_app.h:15`  
Sources: B-09, C-08. Action: refactor.

KWS_RING_SLOTS is a Kconfig option, but Python hard-codes 32. test_pipeline asserts hwm == 32, and test_m1 asserts hwm < s.get('slots', 32), but no line prints slots, so the fallback is always used. A build with fewer slots (a natural way to provoke overload in the debug episode) breaks test_pipeline and makes test_m1's check unable to fail. Stride and window literals are repeated as well. In ml/kws/clip.py 'STRIDE' means 1600 samples, while everywhere else it means 10 frames.

Reproduce: Build qemu-m33 with -DCONFIG_KWS_RING_SLOTS=8: kws.app.pipeline fails at `hwm == 32` with correct firmware, and test_m1's `hwm < 32` can then never fail.

**F38. KWS_FRAME_F_STREAM is documented but never set; sched.inflight_seq is undocumented and unread**  
Where: `lib/kwscore/include/kws/ring.h:32`, `app/src/producer_stream.c:82`, `app/src/producer_timer.c:26`, `lib/kwscore/src/sched.c:73`, `host/kwshost/seqcheck.py:36`  
Sources: B-11, E-14. Action: refactor.

ring.h documents flags bit 0 as 'came from the host stream path', but both producers write flags = 0, which misleads anyone reading ring slots in the debugger during the episode. The wire t_host_us is discarded. inflight_seq is written and never read by code; it is only useful in the debugger, which is not documented. check_sequence is used only by its unit test (it stays, see stays). The features.h and kws_app.h sub-claims were dropped in verification.

Reproduce: `grep -rn KWS_FRAME_F_STREAM app lib` finds only the define. producer_stream.c:82 has `f->flags = 0U;`.

**F39. Host tools are unpinned, the plan's host pyproject.toml is missing, pytest's rootdir is $HOME, and setup writes outside the repo**  
Where: `scripts/setup-tools.sh:46`, `scripts/setup-tools.sh:52`, `scripts/setup-tools.sh:2`, `scripts/setup-tools.sh:41`, `scripts/ci.sh:25`, `docs/plan.md:174`, `docs/plan.md:60`, `docs/versions.md:13`, `scripts/flash.sh:26`  
Sources: B-12, D-08, E-15, D-10. Action: reproducibility fix.

setup-tools installs west, pyocd, pytest, pyserial and smpmgr unpinned (plus Zephyr's '>=' requirement files), so versions.md only records what happened to be installed. smp.sh depends on smpmgr's exact CLI. Plan Task 1 (ticked) lists a host pyproject.toml that was never created. With no repo pytest config, pytest uses $HOME/pyproject.toml as rootdir/configfile, and ci.sh's host step writes ~/.pytest_cache. setup writes ~/.cmake/packages and the uv-managed Python under ~/.local/share/uv, although the header says everything stays in the repo. The pyocd MCXN947 pack was installed by hand and is not scripted. The kwshost commands do run with PYTHONPATH=host (cli docstring), so the impact is reproducibility only.

Reproduce: `.venv/bin/python -m pytest -p no:cacheprovider host/tests --co | head -4` shows rootdir $HOME, configfile pyproject.toml. `git ls-files | grep pyproject` lists only ml/pyproject.toml.

**F40. Pinning and idempotence gaps in the manifest, setup and CI scripts**  
Where: `manifest/west.yml:10`, `.github/workflows/ci.yml:8`, `scripts/setup-tools.sh:24`, `scripts/setup-tools.sh:28`, `scripts/ci.sh:34`, `scripts/ci.sh:12`, `scripts/gpu.sh:12`  
Sources: D-14. Action: reproducibility fix.

Six gaps. (1) Zephyr is pinned by the mutable tag v4.5.0; the SHA appears only in versions.md. (2) actions/checkout@v4 floats. (3) sha256.sum comes from the same release it verifies, and versions.md has only truncated hashes. (4) `uv run` without --locked would silently re-lock the tracked ml/uv.lock. (5) An interrupted SDK extraction leaves $SDK_DIR, so the next run skips extraction. (6) ci.sh twister renames old output dirs, and nine copies (about 4 GB) have piled up.

Reproduce: `du -sh build/twister-ci*` lists 9 directories. setup-tools.sh:28 checks only `[ ! -d "$SDK_DIR" ]`.

**F41. The feature cache is never invalidated when the feature code, seed or data change**  
Where: `ml/kws/data.py:120`, `ml/kws/evaluate.py:52`, `ml/kws/quantize.py:22`  
Sources: D-13. Action: reproducibility fix.

data.build() reuses build/ml/cache/features_aug{n}.npz whenever it exists. The key is only n_aug, and no CLI exposes the force parameter. After an MFCC change, training, quantisation and the 'INT8, Python features' accuracy use stale features, while the C front-end column is rebuilt by mtime. The C-vs-Python comparison in model.md would then silently compare stale against fresh features.

Reproduce: Change LOG_EPS in ml/kws/features.py, then `uv run --directory ml python -m kws.evaluate`: x_test comes from the old npz (reproduced in verification with a scratch cache).

**F42. QEMU launch, pty and stop logic is duplicated, and the qemu-stream check has diverged from tests/board**  
Where: `scripts/qemu_stream.py:68`, `scripts/qemu_stream.py:33`, `scripts/qemu_stream.py:47`, `scripts/qemu_stream.py:75`, `tests/board/kwsboard.py:194`, `tests/board/test_m1_input.py:43`, `scripts/qemu-run.sh:25`  
Sources: B-13, C-07. Action: refactor.

kwsboard.QemuTarget and scripts/qemu_stream.py have the same PTY_RE, the same `west build -t run` Popen and the same qemu.pid stop logic. tests/board halves the QEMU stream rate, because 1x 'runs out of host CPU' (plan Task 8), while qemu_stream.py (the source of the Task 7 numbers) still streams at 1x, and its own log shows ring drops. Its pass therefore depends on host load. It is also the only app-level test of restart, garbage and bad CRC, and it runs in neither ci.sh nor the workflow.

Reproduce: Compare qemu_stream.py:75 (FrameSender(port), 10 ms) with test_m1_input.py:43-46 (rate *= 0.5). The final S line in build/logs/qemu-stream.log has drop=9 hwm=32 at 1x.

**F43. flash.sh hard-codes the audio partition address instead of reading the devicetree**  
Where: `scripts/flash.sh:24`, `app/boards/frdm_mcxn947_mcxn947_cpu0.overlay:40`, `ml/kws/clip.py:31`  
Sources: B-15. Action: reproducibility fix.

clip.c takes the address from the devicetree, but flash.sh hard-codes CLIP_ADDR=0x194000. The plan allows the layout to move ('if MCUboot swap mode needs an extra sector ... adjust'). If it does, `flash.sh --clip` writes the clip to the old address, possibly into image-1, while the firmware reads from the new one. The values match today.

Reproduce: Change audio_partition's reg in the overlay and rebuild. `scripts/flash.sh --clip <dir>` still programs 0x194000.

**F44. expected_features.csv is generated by a separate command and no test pins it**  
Where: `ml/kws/ref_features.py:29`, `ml/kws/clip.py:41`, `ml/tests/test_model.py:72`, `tests/board/test_m2_realtime.py:32`  
Sources: B-17. Action: refactor.

clip.expected() already computes the C front-end features of every window, and ref_features.py repeats the same loop in a separate command to write expected_features.csv. No test regenerates or compares that CSV, so re-running quantize/clip/export without ref_features leaves a stale reference. QEMU board-selftest would catch an input-scale change, which limits the impact.

Reproduce: Re-quantise and run kws.clip and kws.export: the ml tests pass, and expected_features.csv keeps the old quantisation.

**F45. A stream session of 100 frames or fewer is discarded as 'old' instead of counting as a restart, and the producer comment says otherwise**  
Where: `lib/kwscore/src/sched.c:21`, `app/src/producer_stream.c:11`, `app/src/producer_stream.c:69`, `host/kwshost/sender.py:28`  
Sources: B-06. Action: docs.

A backward jump counts as a restart only if it exceeds one window (the documented contract, plan.md:308). After a 1 s session, the next `kwshost send` from seq 0 is d=-100, so every frame is seq_old and produces no R line. producer_stream.c says a new session from seq 0 'is a stream restart'. Control frames that could mark session starts are ignored by the device.

Reproduce: Two `kwshost send --wav <1 s wav>` runs give S old=100 and no R line from the second run (a model of sched.c confirms this).

**F46. First and last dropped seq are recorded but never reach an output line**  
Where: `app/src/consumer.c:109`, `app/src/kws_app.h:63`, `lib/kwscore/include/kws/ring.h:15`, `docs/plan.md:83`, `docs/plan.md:412`  
Sources: A2-08. Action: fix (failing test first). Integrator decision: appended to the S line as dfirst=/dlast= (plan step R8).

post_stats() takes a snapshot that includes drop_first_seq/drop_last_seq and then discards both; kws_msg.s has no fields for them. The contract only says they are 'recorded', and the debugging episode reads the kws_ring global with a debugger (`kws reset` clears them, so they do not span episodes). They are missing from S-line logs.

Reproduce: `grep -rn drop_first_seq app host` shows no output path.

**F47. Expected labels for windows 13, 14 and 16 are exact INT8 ties**  
Where: `tests/board/checks.py:33`, `app/audio/expected_results.csv:15`, `app/audio/expected_results.csv:16`, `app/audio/expected_results.csv:18`, `tests/board/test_m0_boot.py:38`, `app/Kconfig:72`  
Sources: A4-06. Action: left open. Reason left open: needs the board: QEMU reproduces all three ties exactly, and only the M0/M2 runs show whether the M33 hard-float front end moves them. If mismatches appear only at w%120 in {13,14,16}, add a top-1/top-2 margin column (ml/kws/clip.py) and tie tolerance in compare.py and the self-test

For w=13, 14 and 16 the top two INT8 scores are equal, so the expected label is only argmax's tie-break; a ±1 LSB change in one of the 490 inputs flips w=13 in 24 % of cases. checks.labels allows zero mismatches and the self-test scores all three among its first 30 windows (max 2 bad). QEMU matches bit-exactly today. The board's hard-float/FMA front end might not.

Reproduce: review-A4 margins.py on the committed model: margins (0,13),(0,14),(0,16).

**F48. Polled printk busy-waits about 10 % of the CPU and would skew the M4 CPU-busy figures**  
Where: `app/src/report.c:23`, `app/src/report.c:30`, `docs/plan.md:406`, `app/prj.conf:4`  
Sources: K-05. Action: left open. Reason left open: needs the board: the fix belongs to the Task 13 measurement design (measure with report output suppressed or buffered, or subtract the report thread's runtime), and it can only be validated with on-board CPU-busy numbers

All KWS lines go out through printk to the polled UART console (uart_poll_out spins on TDRE) at 115200 Bd. 10 R lines plus 1 S line per second keep the priority-10 report thread spinning about 0.1 s of every second. An idle-thread CPU-busy measurement in Task 13 will count that time on both the CPU and NPU builds.

Reproduce: (10×106 + 180) chars/s × 10 bits / 115200 ≈ 0.108 s/s.

**F49. Build variants are defined twice (build.sh and sample.yaml)**  
Where: `scripts/build.sh:25`, `app/sample.yaml:60`, `app/sample.yaml:84`, `scripts/ci.sh:42`  
Sources: B-14. Action: left open. Reason left open: not worth the churn: the copies are identical, the MCUboot key difference is deliberate, board-selftest already compiles the QEMU stream overlay, and routing build.sh through `west build -T` would put the protected board entry points at risk before the board

The frdm-stream and frdm-stream-vcom arguments appear in both build.sh and sample.yaml (identical today). The MCUboot key difference is intentional, and the twister CONFIG_KWSCORE=y is redundant. The QEMU stream overlay is compiled only by ci.sh board-selftest.

Reproduce: Diff build.sh:25-36 against sample.yaml:60-88.

### Refuted during verification (not carried)

- A4-09 (Minor) Stream frames whose type is not audio vanish without any counter: The claimed effect can't happen with the shipped tools. Every sender hardcodes TYPE_AUDIO, and the CRC covers the type byte, so corruption in transit lands in rx_bad and never produces a non-audio frame. The contract makes type 2 a valid frame type. It defines -EPROTO only for magic or version and never asks the decoder to check the type. Ignoring control frames is intended and commented at produc...
- B-10 (Minor) Debug-episode instrumentation recorded but never reported: The facts are right: post_stats leaves out drop_first_seq, drop_last_seq, gaps and last_gap_seq. Calling that a defect misreads the contract. Design decision 2 (plan.md:82) only asks for first/last dropped seq to be "recorded", and the ring does that. The S-line field list is fixed at plan.md:137 and extended at :310, and none of these fields is in it. Task 14 (plan.md:412) lists "first/last dropp...
- D-11 (Minor) ci.sh board-selftest ignores a failed qemu-m33 build: The bash part is right: under set -e a failure in the first command of an && list does not stop the script, and build.sh prints nothing when it fails. The claimed effect, a self-test that passes against a stale image, cannot happen, though. QemuTarget.boot does not run the existing binary. It runs `west build -d <dir> -t run`, and Zephyr's run_qemu target DEPENDS on the zephyr.elf target, so CMake...

## Refactor plan

Rules for every step:
- Each commit makes the code easier to read, test or reproduce, or fixes a verified defect; no churn.
- A refactor keeps behaviour, and the existing tests named in the step prove it.
- A fix starts with a test that fails on the old code. The commit is named `h2: fix <what>`; behaviour-preserving
  steps are named `h2: refactor <what>`.
- Fast tests run after every commit: `bash scripts/ci.sh host` plus twister on `tests/kwscore`, and
  `kws.app.*` when app code changed.
- Constraints that stay:
  - the pinned versions;
  - the wire format and its golden vectors;
  - `bash scripts/board-detect.sh` and `bash scripts/board-test.sh all`, with the same names and arguments;
  - every R/S field name and meaning (fields are only appended);
  - the debugging-episode instrumentation (counters, `kws_ring` head/tail and dropped-seq range,
    `sched.inflight_seq`, timestamps, `kws stats/reset/inject/features`).

The work runs in four phases. Implementers work in isolated worktrees and hand back one patch per step; the
integrator reviews, applies, tests and commits each one. Phases 1a and 1b touch disjoint files and run in
parallel. Phase 2 builds on 1a, phase 3 on everything before it.
Step ids P<n> are the synthesis numbering (traceable to the findings); R8 is an integrator addition.

### Phase 1a: firmware build and identity (lib/kwscore tests, app build files, version.c, clip.c, build.sh)
1. **P1** `h2: refactor tests: sched ring drops, long holes and lost_seq` (F18).
   - `test_skip_then_recover` runs with the app's 32 slots and a slow phase that really drops; it asserts
     drops, gap windows, and lost_seq == drop after the drain.
   - New `test_hole_longer_than_window`.
   - The random invariant test prints its seed.
   - The tests must pass on HEAD and kill the `lost_seq += MIN(missing, stride)` mutant.
2. **P2** `h2: refactor tests: wire rejects wrong magic and n/length mismatch` (F19), C and Python. Vectors
   unchanged.
3. **P3** `h2: fix board images built without the board conf` (F02).
   - `app/CMakeLists.txt` stops the configure step with a clear message when a board build lacks its board conf
     (frdm: FPU, CMSIS-DSP, CMSIS-NN kernels; an521: CMSIS-DSP, CMSIS-NN). The test is this check firing on the
     stale `build/app-frdm-mcuboot`.
   - `scripts/build.sh` uses `-p always` for every target.
   - `lib/kwscore` globs with CONFIGURE_DEPENDS.
4. **P4** `h2: fix clip pointer adds the flash base twice` (F01).
   - A BUILD_ASSERT that the clip lies inside the mapped flash fails first; then
     `CLIP_PTR = DT_REG_ADDR(audio_partition)`.
5. **P5** `h2: fix banner slot= reports the flash-area ID` (F05). The partition ID is mapped to slot 0/1; this is
   checked by disassembly of a scratch frdm-mcuboot build.
6. **P19** `h2: fix banner git= frozen at first configure and never dirty` (F14).
   - An always-run CMake step writes `kws_git.h` from `git describe --always --dirty`.
   - Test: the tests/app banner check compares git= with the tree.
7. **P20** `h2: fix first board run can test an unprogrammed audio partition` (F15, firmware part).
   - The V line gains `clip=<crc32>` (`none` on stream builds); results.py treats it as a string.
   - test_m0 checks it against `app/audio/clip.bin`.
8. **P21** `h2: fix hwm checks assume 32 ring slots` (F37 part). The V line gains `slots=`; the tests read it.

### Phase 1b: ML pipeline and reproducibility (ml/, pyproject.toml, setup-tools.sh, ci.sh, gpu.sh, manifest, CI)
9. **P32** `h2: fix ml tests need git-ignored build/ml artefacts` (F22). The ml tests use the committed model
   (`app/model/model_data.c`). The test is a `git archive` copy without build/ml, which fails first.
10. **P33** `h2: refactor ml: write expected_features.csv together with expected_results.csv` (F44).
    `kws.ref_features` becomes a thin wrapper, and the regeneration is pinned by a byte-identical test.
11. **P34** `h2: fix dataset download and checksum not scripted` (F23). `python -m kws.data fetch` verifies
    against the versions.md sha256 values.
12. **P35** `h2: fix feature cache not invalidated` (F41). The cache key hashes the feature/data sources, seed,
    augmentation and dataset checksums.
13. **P36** `h2: fix host tools unpinned and pytest rootdir outside the repo` (F39).
    - A root `pyproject.toml` pins the versions.md host tools and holds the pytest config.
    - setup-tools installs from it and records the pyocd pack.
14. **P37** `h2: fix pinning and idempotence gaps in manifest and scripts` (F40).
    - Zephyr is pinned by commit (same as v4.5.0); SDK checksums are embedded.
    - `uv run --locked`; twister `--clobber-output`.
    - `ci.sh fast` becomes the per-commit fast test set.
15. **P38** `h2: fix GitHub workflow cannot build with Zephyr v4.5` (F25). The image moves to the v0.29.4 series
    that Zephyr v4.5.0's own CI uses (SDK 1.0.1), checkout is pinned, and the steps run `scripts/ci.sh`.
    Unverifiable offline; that is stated in the file.

### Phase 2: real-time path (lib/kwscore sched/features/timebase, app consumer/report/producers)
16. **P15** `h2: fix warm-up boundaries inside a gap counted as skipped windows` (F12). The scheduler verdict
    reports how many crossed boundaries had a full window. New ztest `test_warmup_gap_not_skipped`.
17. **P16** `h2: fix MFCC column phase drifts from seq after restarts and long holes` (F07).
    - The verdict gains `start`; on start the consumer re-initialises the feature state and aligns the column
      phase to seq parity (`kws_fe_align`).
    - The silence fill keeps parity.
    - Test: a QEMU/board stream test with a 101-frame hole, a restart after an odd count and an odd first seq
      must match `expected_results.csv`.
18. **P17** `h2: fix kws stats/reset wait until the ring drains` (F08).
    - Control requests are serviced after every frame.
    - `kws reset` records the newest dropped seq, and holes at or before it are not counted after the reset, so
      lost == drop still holds after a reset under overload. This is documented in sched.h and the shell help.
    - Test: `test_stats_and_reset_under_overload` plus a ztest.
19. **P18** `h2: fix stream-path timestamps lose cycle-counter wraps while idle` (F13).
    - Use the kernel's 64-bit cycle counter (`k_cycle_get_64`). It is on in the frdm build; enable it on QEMU
      if Kconfig allows.
    - Otherwise use a stateless extension from `k_uptime_ticks()` with a ztest across several wraps.
    - The hand-rolled `now64()` goes.
20. **R8** `h2: fix first and last dropped seq never reach the output` (F46, integrator decision). The S line
    gains `dfirst=` and `dlast=` (appended), so the episode's before/after logs carry them. The debugger
    symbols stay.
21. **P23** `h2: refactor stream frames carry KWS_FRAME_F_STREAM` (F38). `inflight_seq` is documented as
    debugger-visible.
22. **P24** `h2: fix kws features dump blocks the inference thread` (F26). The dump is copied and printed by the
    report thread, with the same `KWS F` format.

### Phase 3: host tools and board harness (host/kwshost, tests/board, tests/app, scripts/smp|flash|board-detect|qemu-stream)
23. **P6** `h2: fix smp.sh upgrade never marks the image for test` (F04).
    - The sequence becomes: upload, `image state-write <hash>` (test), verify pending, reset.
    - Test: a fake smpmgr records the call sequence.
24. **P7** `h2: fix board harness reads a banner printed while flashing` (F06). Lines queued during flashing are
    logged as notes, then the target is reset explicitly. Pure unit test with a fake target.
25. **P8** `h2: fix VCOM detection is case-sensitive and differs from board-detect.sh` (F16). One
    case-insensitive pattern.
26. **P9** `h2: fix same-day board logs are appended into one file` (F20). Session timestamp in the log name.
27. **P10** `h2: fix board result logs ignored by git` (F21). `!docs/results/**/*.log`.
28. Harness default for F15 (part of P20's fix, harness side): `board-test.sh all` programs the clip with the
    first flash of a session (`--no-flash-clip` to skip). The STATUS command keeps its name and arguments.
29. **P11** `h2: fix kwshost check flags gap-run windows and restarts as misaligned` (F09).
30. **P12** `h2: fix stream-path trailing and restart drops reported as accounting errors` (F10):
    `check_accounting(path=timer|stream)`.
31. **P13** `h2: fix accounting checks diverge and kwshost check reads only the last S line` (F11, F31). One rule
    set in `kwshost.seqcheck`, used by `kwshost check`, `tests/board/checks.py` and `tests/app`; every S line is
    checked.
32. **P14** `h2: refactor tests: stream restart and garbage scenario into tests/board` (F42, F25 part).
    `scripts/qemu_stream.py` becomes `test_m1_input.py::test_stream_restart_and_garbage`, and `qemu-stream.sh`
    a wrapper.
33. **P22** `h2: refactor host: stride, window and clip constants in one module` (F37).
    `host/kwshost/constants.py`.
34. **P25** `h2: fix kwshost send/throughput hard-code 1 Mbaud and need a WAV` (F17).
35. **P26** `h2: fix kwshost throughput passes below 64,000 B/s` (F29).
36. **P27** `h2: fix Python wire decoder classifies rejects unlike C` (F30).
37. **P28** `h2: fix kwshost report drops S fields and miscounts KWS E lines` (F32 part).
38. **P29** `h2: refactor host: one KWS line parser for compare, kwsboard and tests/app` (F32).
39. **P30** `h2: refactor tests: host timestamps and recovery times for M2 overload and M3 reboots` (F27, F28).
40. **P31** `h2: fix flash.sh clip address not checked against the devicetree` (F43).

### Phase 4: docs
41. **P40** `h2: refactor docs: plan interfaces and device lines as built` (F33, F45).
42. **P41** `h2: refactor docs: as-built notes, model reproduction, STATUS and README` (F34, F35, F36, F24).
    README gets the first-screen split of what is reused and what is designed here.
43. **P39** (footprint and design risk 1, F03) moves to Step 3. It is remeasured from a pristine build in the
    clean worktree at the final commit, so the numbers belong to the code that ships.

### What moves where
- One accounting rule set: `host/kwshost/seqcheck.check_accounting(path=...)`. Today the rules live separately
  in tests/board/checks.py, tests/app/test_pipeline.py and kwshost check.
- One KWS line parser: `host/kwshost/results.parse_line`. Today compare.py, tests/board/kwsboard.py and
  tests/app/conftest.py each keep their own regexes.
- Python constants (stride 10 frames, window 100, clip 120 windows, score tolerance 3) go to
  `host/kwshost/constants.py`.
- `scripts/qemu_stream.py`'s scenario moves into `tests/board/test_m1_input.py`. The script and its private
  QEMU/pty code go.
- `expected_features.csv` is generated by `ml/kws/clip.py` together with `expected_results.csv`; the dataset
  fetch moves into `ml/kws/data.py`.
- Host tool pins and the pytest config go to a root `pyproject.toml`.
- The consumer's 64-bit time base goes to the kernel's 64-bit cycle counter (or `lib/kwscore` timebase.h).
- Scheduler verdict fields (`full`, `start`) and the reset baseline stay in `lib/kwscore`, where ztest covers
  them.

### What deliberately stays
- Gap-run windows keep running on the first frame after a hole, and their R line keeps that frame's seq (w = floor). It matches the contract `seq=<last frame seq>` and sched.h ('only the newest window can still run'). The windows carry gap=1 and are not scored. Changing the device would change an existing field meaning, so the host check adapts instead (F09).
- inf_us keeps including the `kws inject` delay. inject models a slow inference, and with inject 0 (all Task 11 acceptance runs) inf_us is pure Invoke time. Changing it would change an existing field's meaning, and the recovery computation (step 30) relies on it. The semantics are documented instead (F33).
- The S-line proc stays 'frames released from the ring'; no acc= field is added. Every released frame passes kws_sched_on_frame exactly once, so accepted + old == proc is an identity too. A new field would add no check. Documenting proc and accepted = proc - old is enough.
- seqcheck.check_sequence and test_seqcheck_gaps_dups_reorder stay. Plan Task 4 names that test, it is cheap, and it fits host-side seq logs. The plan text is corrected to say what kwshost check verifies.
- sched.inflight_seq stays (documented as debugger-visible). During the on-board debugging episode it shows which window is being inferred. Removing it would hide instrumentation.
- The consumer glue (frame, fill, features, decide) stays in app/src/consumer.c. After F07 the alignment is covered by the QEMU/board stream test and the sched ztests. Moving the hot path into lib/kwscore before the board would add risk for limited gain.
- KWS_STATS_EVERY stays run-based (an S line every 10 results). About 1 s at normal load, which matches Task 10. Under overload the R lines (one per run, with device time) carry what the recovery measurement needs, and after F08 `kws stats` answers immediately.
- The C/Python wire codec mirror, golden vectors and generated tables (features_tables.h, labels.h, expected_top.inc) stay. They are deliberate, pinned mirrors tested against the same vectors. F30 aligns only the Python reject classification.
- No QEMU MCUboot + SMP test. mps2/an521/cpu0 (secure) has no MCUboot partitions in Zephyr v4.5, so it would be a large new target before the board. The fake-smpmgr test (step 6) and the first M3 run cover F04.
- The self-test keeps no verdict deadline and no confirm retry. An unconfirmed image reverts at the next reset, which is the safe direction. act=unconfirmed cannot occur in any built image (all set KWS_SELFTEST_REBOOT). A deadline or watchdog is a separate design choice (see notes).
- The wire t_host_us is not stored in ring slots. It would grow struct kws_frame (ring RAM, slot layout seen in the debugger). The input path is fixed per image. A separate decision if the episode wants host send time next to t_rx.
- Pinned versions in docs/versions.md are unchanged. No pin was found wrong. Steps 36 and 37 enforce the recorded versions instead of changing them.
- Leave-open items F47-F49 (INT8 tie windows, polled-console CPU share, build-variant duplication). Each needs the board or a user decision, or is not worth the churn; the reason is in each finding. F46 is implemented (R8).

### Open design decisions
- **Self-test deadline or confirm retry:** an image that never reaches 30 non-gap windows, or whose confirm write
  fails, stays unconfirmed and reverts at the next reset. That is the safe direction. A verdict deadline or
  watchdog is a design choice.
- **Session-start control frame:** one would make stream restarts explicit, but it extends the wire format (C,
  Python, vectors and docs together). For now, restarts are inferred from seq, and `kwshost send --seq0` works
  around back-to-back short sessions.
- **Host send time in ring slots:** storing `t_host_us` in each slot would grow `struct kws_frame`, which the
  debugger shows during the episode.
- **Deterministic training:** `enable_op_determinism()` for future training runs. It cannot reproduce the
  committed model, so `app/model/model_data.c` stays the root artefact.
