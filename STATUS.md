STATE: RUNNING
REFACTOR: DONE 2026-12-02 (docs/review/refactor.md)

On 2026-12-02 the MCU-Link stopped enumerating during upgrade testing. It came back after a replug by hand on 2026-12-03; the attach-only M0 check found the M3 upgrade image (0.1.1) running, so the M0 power-cycle check is still open. The signed M0 baseline is restored and board work continues with M3 upgrade and recovery, then M4. The USB CDC ACM port enumerates; a throughput run needs a udev rule that gives the host user access.

The [board results](docs/review/h2.md) cover signed boot after reset, continuous timer and VCOM input, CPU inference latency, and recovery from overload. For the Neutron comparison, sign in to NXP, download the eIQ Toolkit and install `neutron-converter` on the build host's `PATH` so the same KWS model can be converted.
