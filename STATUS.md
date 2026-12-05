STATE: WAITING-USER
REFACTOR: DONE 2026-12-02 (docs/review/refactor.md)

The [hands-on debugging episode](docs/review/debug-episode-guide.md) is still open.
On the FRDM-MCXN947 USB1 stream image, both `west debug` and a separate
`west debugserver` with GDB connected to CPU0 through pyOCD. After detach,
the VCOM counters showed eight USB1 frames processed after each connection.
The guide lists the LinkServer commands and individual probes that remain untried.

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
during an upgrade still needs a board operator.

Over [USB1 CDC](docs/results/m1.md#usb1-cdc-stream), the board received and
processed all 60,000 frames in ten minutes at 1×, with zero skipped windows
or deadline misses. At 2× it processed all 2,000 frames in ten seconds
(67,655 wire B/s) and skipped 61 inference windows. In a separate
[unpaced ten-second run](docs/results/m0.md), the host wrote 50,828 frames,
18,073 reached the ring and the consumer processed 64.

[M4](docs/results/m4.md) compared CMSIS-NN with the Neutron backend built
with eIQ Neutron SDK 3.3.1 on the FRDM-MCXN947. Over the same 200 timer-fed
windows, median latency from last frame to result was 58,449 µs on the CPU
and 4,625 µs on Neutron. CPU busy time was 70.96% and 17.15% respectively.
The backends agreed on the top label in 195 of 200 windows. The five
disagreements occurred at four positions in the repeating clip. Both backends
received identical input tensors at those four positions.
