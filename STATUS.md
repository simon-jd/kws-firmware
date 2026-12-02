STATE: RUNNING
REFACTOR: DONE 2026-12-02 (docs/review/refactor.md)
Ready: Tasks 1-8 plus the host side of M3 (self-test/confirm, SMP, 0.1.0/0.1.1/fault images) are built and pass on QEMU (CI green); with the FRDM-MCXN947 (MCU-Link USB) plugged in, M0-M4 run on the board (`bash scripts/board-detect.sh`, then `bash scripts/board-test.sh all`).
Also needed for M4: `neutron-converter` (eIQ Toolkit, NXP login download) is not installed, so there is no NPU build of the app; install it and put it on PATH to add one. Until then M4 covers the CPU side only (end-to-end latency, CPU busy time and per-stage timing; no NPU comparison).
Checked: 2026-12-02, `lsusb -d 1fc9:` shows the board's MCU-Link; the board milestones are in progress.
