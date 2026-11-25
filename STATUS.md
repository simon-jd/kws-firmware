STATE: WAITING-BOARD
Ready: Tasks 1-8 plus the host side of M3 (self-test/confirm, SMP, 0.1.0/0.1.1/fault images) are built and pass on QEMU (CI green); plug the FRDM-MCXN947 (MCU-Link USB) in and rerun to start M0-M4 on the board (`bash scripts/board-detect.sh`, then `bash scripts/board-test.sh all`).
Also needed for M4: `neutron-converter` (eIQ Toolkit, NXP login download) is not installed; install it and put it on PATH, or M4 is limited to the prepared NPU build without the converted model.
Checked: 2026-11-25, `lsusb -d 1fc9:` empty.
