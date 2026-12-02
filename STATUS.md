STATE: WAITING-BOARD
REFACTOR: DONE 2026-12-02 (docs/review/refactor.md)

On 2026-12-02 the MCU-Link stopped enumerating during upgrade testing. The installed firmware revision is unknown. After a physical reconnect, capture the running image with the M0 attach-only check before resetting or flashing, then verify the signed baseline before resuming upgrade tests.

The [board results](docs/review/h2.md) cover signed boot after reset, continuous timer and VCOM input, CPU inference latency, and recovery from overload. M4 CPU measurements can proceed when the board reconnects. For the Neutron comparison, sign in to NXP, download the eIQ Toolkit and install `neutron-converter` on the build host's `PATH` so the same KWS model can be converted.
