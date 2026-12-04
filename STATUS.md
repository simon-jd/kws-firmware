STATE: WAITING-USER
REFACTOR: DONE 2026-12-02 (docs/review/refactor.md)

Waiting for the hands-on debugging episode on the board, done by hand ([guide](docs/review/debug-episode-guide.md)). The guide's board commands were run on the FRDM-MCXN947 to check them, except the CDC stream and LinkServer ones; the guide says which and why. The open items in the [review page](docs/review/h2.md) need a person at the board or the build host: the M0 cold start after a physical power cycle, power loss during an M3 upgrade, the udev rule for the CDC port and then the CDC throughput and M1 runs, and `neutron-converter` for the Neutron comparison.

On 2026-12-02 the MCU-Link stopped enumerating during upgrade testing. It came back after a replug by hand on 2026-12-03; the attach-only M0 check found the M3 upgrade image (0.1.1) running, so the M0 power-cycle check is still open. M3 then passed on the board: an SMP upgrade confirmed by its self-test, rollback of a faulty image, and probe resets during an upload and during an MCUboot swap; the power-loss check during an upgrade waits for a board operator. M4 then measured the CPU side on the board: CPU busy time and per-stage timing over 200 timer-fed windows. The Neutron side is not measured. The signed M0 recovery image (`2f2c622`, `scripts/build.sh frdm-mcuboot`) was flashed back on 2026-12-04 at
04:20Z and passed `board-test.sh m0 -m m0` (3 passed, the power-cycle check skipped;
`docs/results/m0/2026-12-04T042016Z-*.log`). The USB CDC ACM port enumerates; the throughput run and the M1 run over it need a udev rule that gives the host
user access.

The [board results](docs/review/h2.md) cover signed boot after reset, continuous timer and VCOM input, CPU inference latency, recovery from overload, upgrade and recovery, and CPU busy time with per-stage timing. For the Neutron comparison, sign in to NXP, download the eIQ Toolkit and install `neutron-converter` on the build host's `PATH` so the same KWS model can be converted.
