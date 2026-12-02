"""The QEMU stream image's byte buffer holds the backlog of a host stall; the board stream images keep the default.

QEMU has no line rate. When the host stalls (the sender, or QEMU itself), the frames written meanwhile reach the
guest afterwards in one burst at emulation speed, and the UART ISR reads them in long runs while the stream thread
waits: what does not fit in the byte buffer counts as rx_ovr. One self-test run showed it after a 5 s gap between S
lines: rx_ovr 2775 beyond the 4096-byte buffer, a peak of about 6.9 KB. boards/mps2_an521_cpu0_stream.conf sizes
the QEMU buffer for one second of the self-test stream. On the board the line rate bounds a burst, so the board
stream images keep KWS_STREAM_RX_BUF's default.
"""

import re
from pathlib import Path

from kwshost import frame
from kwshost.constants import FRAME_SAMPLES, FRAMES_PER_S

ROOT = Path(__file__).resolve().parents[2]

APP = ROOT / "app"
QEMU_STREAM_CONF = APP / "boards" / "mps2_an521_cpu0_stream.conf"
RING_BUFFER_MAX = 32767  # Zephyr ring_buf without CONFIG_RING_BUFFER_LARGE: UINT16_MAX / 2
SELF_TEST_RATE = 0.5  # tests/board/test_m1_input.py _stream_rate on QEMU (checked below)


def _rx_buf(conf: Path) -> int | None:
    m = re.search(r"^CONFIG_KWS_STREAM_RX_BUF=(\d+)\s*$", conf.read_text(), re.M)
    return int(m.group(1)) if m else None


def _wire_frame_bytes() -> int:
    return len(frame.encode(frame.Frame(frame.TYPE_AUDIO, 0, 0, [0x0101] * FRAME_SAMPLES)))


def test_the_qemu_stream_build_uses_the_qemu_stream_conf():
    build_sh = (ROOT / "scripts" / "build.sh").read_text()
    m = re.search(r"^\s*qemu-m33-stream\)\n(.*?);;", build_sh, re.M | re.S)
    assert m, "no qemu-m33-stream target in scripts/build.sh"
    assert "boards/mps2_an521_cpu0_stream.conf" in m.group(1), m.group(1)


def test_the_self_test_rate_is_the_one_sized_for():
    src = (ROOT / "tests" / "board" / "test_m1_input.py").read_text()
    body = src.split("def _stream_rate(", 1)[1].split("\ndef ", 1)[0]
    assert re.search(r"if ctx\.qemu:.*?return rate \* " + re.escape(str(SELF_TEST_RATE)) + r"\b", body, re.S), body


def test_the_qemu_stream_buffer_holds_one_second_of_the_self_test_stream():
    size = _rx_buf(QEMU_STREAM_CONF)
    one_second = int(FRAMES_PER_S * SELF_TEST_RATE) * _wire_frame_bytes()
    assert size is not None and one_second <= size <= RING_BUFFER_MAX, (size, one_second)


def test_the_board_stream_images_keep_the_default_buffer():
    confs = [APP / "stream.conf", APP / "stream_vcom.conf", APP / "boards" / "frdm_mcxn947_mcxn947_cpu0_stream.conf",
             APP / "prj.conf", APP / "boards" / "frdm_mcxn947_mcxn947_cpu0.conf"]
    for conf in confs:
        assert _rx_buf(conf) is None, conf
    assert "default 4096" in (APP / "Kconfig").read_text().split("config KWS_STREAM_RX_BUF", 1)[1].split("config ", 1)[0]
