STATE: WAITING-BOARD
REFACTOR: DONE 2026-12-02 (docs/review/refactor.md)

On 2026-12-02 the MCU-Link stopped enumerating during upgrade testing. The installed firmware revision is unknown. After a physical reconnect, capture the running image with the M0 attach-only check before resetting or flashing. Board testing resumes with baseline restoration, upgrade recovery and the M4 CPU measurements.

The [board results](docs/review/h2.md) cover signed boot after reset, continuous timer and VCOM input, and CPU inference latency. The Neutron comparison requires a KWS model built with NXP's neutron-converter.
