STATE: RUNNING
REFACTOR: DONE 2026-12-02 (docs/review/refactor.md)

On 2026-12-02 the MCU-Link stopped enumerating during upgrade testing. It came back after a replug by hand on 2026-12-03; the attach-only M0 check found the M3 upgrade image (0.1.1) running, so the M0 power-cycle check is still open. M3 then passed on the board: an SMP upgrade confirmed by its self-test, rollback of a faulty image, and probe resets during an upload and during an MCUboot swap; the power-loss check during an upgrade waits for a board operator. M4 then measured the CPU side on the board: CPU busy time and per-stage timing over 200 timer-fed windows. The Neutron side is not measured. The signed M0 baseline is restored. The USB CDC ACM port enumerates; a throughput run needs a udev rule that gives the host user access.

The [board results](docs/review/h2.md) cover signed boot after reset, continuous timer and VCOM input, CPU inference latency, recovery from overload, upgrade and recovery, and CPU busy time with per-stage timing. For the Neutron comparison, sign in to NXP, download the eIQ Toolkit and install `neutron-converter` on the build host's `PATH` so the same KWS model can be converted.
