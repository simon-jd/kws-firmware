STATE: WAITING-USER
REFACTOR: DONE 2026-12-02 (docs/review/refactor.md)

The [hands-on debugging episode](docs/review/debug-episode-guide.md) is still open.
The guide records which commands ran on the FRDM-MCXN947 and which CDC stream and
LinkServer commands remain unverified.

The MCU-Link stopped enumerating during upgrade testing on December 2. After the
December 3 replug, the attach check found the M3 upgrade image (0.1.1) running.
The signed M0 recovery image (`2f2c622`, `scripts/build.sh frdm-mcuboot`) was
restored on December 4 at 04:20Z. The M0 harness then passed three tests and
skipped the physical power-cycle check. On December 5, after both USB cables
were disconnected and power was restored, the attach-only check found that same
signed image confirmed in slot 0. Its estimated start was within one second
of VCOM enumeration. The [M0 results](docs/results/m0.md#physical-cold-start)
include the version response, timing calculation and board logs.

The [board results](docs/review/h2.md) also cover continuous timer and VCOM
input, CPU inference latency, overload recovery and M3 upgrade recovery.
M3 passed an SMP upgrade confirmed by self-test, rollback of a faulty image,
and probe resets during an upload and an MCUboot swap. Physical power loss
during an upgrade still needs a board operator. The USB CDC ACM port enumerates.
Throughput and M1 measurements on that port await the host udev rule.

[M4](docs/results/m4.md) measured CPU busy time and per-stage timing over 200
timer-fed windows. The build host now has eIQ Neutron SDK 3.3.1. Comparing
the same KWS model on CPU and NPU still requires a converted model, the
matching Neutron driver and firmware, and measurements on the board.
