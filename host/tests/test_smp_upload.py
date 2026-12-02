"""scripts/smp_upload.py: an SMP image upload that resends a request with no reply.

The device side is a stand-in for Zephyr's img_mgmt: it keeps its own offset, answers a request at its offset by
taking the data, and answers a request at any other offset with its own offset. Requests or replies can be lost.
"""

import asyncio
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("smp_upload", ROOT / "scripts" / "smp_upload.py")
smp_upload = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(smp_upload)

CHUNK = 100


class Device:
    def __init__(self, size, lose_request=(), lose_reply=(), stuck_at=None):
        self.size, self.off = size, 0
        self.lose_request, self.lose_reply = set(lose_request), set(lose_reply)  # indexes of requests
        self.stuck_at = stuck_at
        self.calls: list[tuple[int, float]] = []

    async def send(self, off, timeout):
        n = len(self.calls)
        self.calls.append((off, timeout))
        if n in self.lose_request:
            raise TimeoutError("request lost")
        if off == self.off and off != self.stuck_at:
            self.off = min(self.size, off + CHUNK)
        if n in self.lose_reply:
            raise TimeoutError("reply lost")
        return self.off


def _run(dev, size, timeout=2.0, retries=3):
    notes = []
    n = asyncio.run(smp_upload.upload(dev.send, bytes(size), timeout, retries, note=notes.append))
    return n, notes


def test_every_reply_arrives():
    dev = Device(350)
    n, notes = _run(dev, 350)
    assert n == 0 and notes == []
    assert [off for off, _ in dev.calls] == [0, 100, 200, 300]
    assert dev.off == 350


def test_the_first_request_has_the_long_timeout():
    dev = Device(250)
    _run(dev, 250, timeout=2.0)
    assert [t for _, t in dev.calls] == [smp_upload.FIRST_TIMEOUT_S, 2.0, 2.0]


def test_a_lost_request_is_sent_again_at_the_same_offset():
    dev = Device(350, lose_request={2})
    n, notes = _run(dev, 350)
    assert n == 1
    assert [off for off, _ in dev.calls] == [0, 100, 200, 200, 300]
    assert notes == ["smp_upload: no reply at offset 200, resend 1 of 3"]
    assert dev.off == 350


def test_a_lost_reply_costs_one_request_and_no_data():
    # The device took the data at 100 but its reply was lost: the resend at 100 gets its offset 200 back.
    dev = Device(350, lose_reply={1})
    n, _notes = _run(dev, 350)
    assert n == 1
    assert [off for off, _ in dev.calls] == [0, 100, 100, 200, 300]
    assert dev.off == 350


def test_a_lost_first_request_is_resent_with_the_long_timeout():
    dev = Device(150, lose_request={0})
    n, _notes = _run(dev, 150)
    assert n == 1
    assert dev.calls[:2] == [(0, smp_upload.FIRST_TIMEOUT_S), (0, smp_upload.FIRST_TIMEOUT_S)]


def test_too_many_lost_requests_in_a_row_fail():
    dev = Device(350, lose_request={1, 2, 3, 4})
    with pytest.raises(smp_upload.UploadFailed, match="no reply at offset 100 after 3 resends"):
        _run(dev, 350, retries=3)
    assert [off for off, _ in dev.calls] == [0, 100, 100, 100, 100]


def test_resends_in_a_row_reset_after_a_reply():
    dev = Device(450, lose_request={1, 2, 3, 5, 6, 7})
    n, _notes = _run(dev, 450, retries=3)
    assert n == 6 and dev.off == 450


def test_a_device_that_stops_advancing_fails():
    dev = Device(350, stuck_at=200)
    with pytest.raises(smp_upload.UploadFailed, match="offset 200 does not advance"):
        _run(dev, 350, retries=3)


def test_an_offset_outside_the_image_fails():
    async def send(off, timeout):
        return 999

    with pytest.raises(smp_upload.UploadFailed, match="outside the image"):
        asyncio.run(smp_upload.upload(send, bytes(350), 2.0, 3))


def test_an_error_reply_fails_at_once():
    calls = []

    async def send(off, timeout):
        calls.append(off)
        raise smp_upload.UploadFailed("device error")

    with pytest.raises(smp_upload.UploadFailed, match="device error"):
        asyncio.run(smp_upload.upload(send, bytes(350), 2.0, 3))
    assert calls == [0]


def test_progress_reports_only_acknowledged_offsets_even_after_a_resend():
    dev = Device(351, lose_request={1})
    acknowledged = []
    asyncio.run(smp_upload.upload(dev.send, bytes(351), 2, 3, progress=lambda *pair: acknowledged.append(pair)))
    assert acknowledged == [(100, 351), (200, 351), (300, 351), (351, 351)]


def test_cutting_the_upload_sends_no_requests_past_the_cut():
    dev = Device(1000)

    def cut(off, length):
        if off >= length // 2:
            raise InterruptedError

    with pytest.raises(InterruptedError):
        asyncio.run(smp_upload.upload(dev.send, bytes(1000), 2, 3, progress=cut))
    assert dev.off == 500 and [off for off, _ in dev.calls] == list(range(0, 500, 100))
