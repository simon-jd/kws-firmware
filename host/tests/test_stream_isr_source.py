"""The stream UART ISR wakes the decoder thread only through kws_stream_rx_wake (app/src/producer_stream.c).

Waking it after every read took most of the CPU on the board's VCOM, whose LPUART interrupts once per byte
(docs/results/m1.md: 1,614 deadline misses in 10 min at 1x). Nothing off the board shows that regression: the
QEMU stream runs at 0.5x and passes either way, and the ztest kws_wire.test_stream_rx_wakes_on_a_delimiter_or_half_full
checks only the two pure functions, not that the ISR uses them. So this test pins the ISR's shape: rx_sem is given
in one place, after the read loop, under kws_stream_rx_wake(delim, <bytes buffered>, <buffer size>), and delim
collects kws_stream_rx_delim over every chunk committed to the byte ring. The behaviour is checked on the board by
test_stream_path at 1x (drop 0, rep_lost 0, misses).
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "app" / "src" / "producer_stream.c"


def _code(text: str) -> str:
    """The C source without comments, whitespace runs folded to one space."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\n]*", " ", text)
    return re.sub(r"\s+", " ", text)


def _block(code: str, start: int) -> tuple[int, int]:
    """(index of the '{' at or after start, index just past its matching '}')."""
    i = code.index("{", start)
    depth = 0
    for j in range(i, len(code)):
        depth += {"{": 1, "}": -1}.get(code[j], 0)
        if depth == 0:
            return i, j + 1
    raise AssertionError("unbalanced braces")


def _isr(code: str) -> str:
    m = re.search(r"static void uart_isr\(", code)
    assert m, "uart_isr not found"
    i, j = _block(code, m.end())
    return code[i:j]


def test_rx_sem_is_given_only_in_the_isr_and_only_once():
    code = _code(SRC.read_text())
    assert len(re.findall(r"k_sem_give\( ?&rx_sem ?\)", code)) == 1, "rx_sem is given in more than one place"
    isr = _isr(code)
    assert len(re.findall(r"k_sem_give\(", isr)) == 1, "the ISR gives a semaphore more than once"
    assert re.search(r"k_sem_give\( ?&rx_sem ?\)", isr), "the ISR does not give rx_sem"


def test_the_give_is_after_the_read_loop_and_under_the_wake_rule():
    isr = _isr(_code(SRC.read_text()))
    loop = re.search(r"while \( ?uart_irq_rx_ready\( ?dev ?\) ?> ?0 ?\)", isr)
    assert loop, "read loop not found"
    _, loop_end = _block(isr, loop.end())
    give = isr.index("k_sem_give(")
    assert give > loop_end, "rx_sem is given inside the read loop"
    guard = re.search(
        r"if \( ?kws_stream_rx_wake\( ?delim ?, ?ring_buf_size_get\( ?&rx_bytes ?\) ?, ?CONFIG_KWS_STREAM_RX_BUF ?\) ?\) ?\{ ?"
        r"k_sem_give\( ?&rx_sem ?\) ?; ?\}",
        isr[loop_end:],
    )
    assert guard, "the give is not exactly: if (kws_stream_rx_wake(delim, ring_buf_size_get(&rx_bytes), "\
        "CONFIG_KWS_STREAM_RX_BUF)) { k_sem_give(&rx_sem); }"


def test_delim_collects_every_committed_chunk():
    isr = _isr(_code(SRC.read_text()))
    assert re.search(r"bool delim = false ?;", isr), "delim does not start false on every ISR entry"
    assert len(re.findall(r"\bdelim =", isr)) == 2, "delim is assigned somewhere other than its start and the loop"
    assert re.search(
        r"ring_buf_commit\( ?&rx_bytes ?, ?\(size_t\) ?n ?\) ?; ?delim = delim \|\| kws_stream_rx_delim\( ?p ?, ?\(size_t\) ?n ?\) ?;",
        isr,
    ), "delim is not delim || kws_stream_rx_delim(p, n) right after each chunk is committed"
