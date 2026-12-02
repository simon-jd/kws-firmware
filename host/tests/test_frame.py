import struct
from pathlib import Path

import pytest

from kwshost import frame
from kwshost.frame import Frame, StreamDecoder, WireError

VEC = Path(__file__).resolve().parents[2] / "tests" / "vectors"


def test_roundtrip():
    pcm = [(i * 997) % 65536 - 32768 for i in range(160)]
    f = Frame(type=frame.TYPE_AUDIO, seq=123456, t_host_us=42, pcm=pcm)
    wire = frame.encode(f)
    assert wire[-1] == 0 and 0 not in wire[:-1]
    assert len(wire) <= frame.MAX_WIRE
    assert frame.decode(wire[:-1]) == f


def test_raw_size_matches_spec():
    f = Frame(type=frame.TYPE_AUDIO, seq=0, t_host_us=0, pcm=[0] * 160)
    assert len(frame.pack_raw(f)) == 336
    assert frame.MAX_COBS == 338
    assert frame.MAX_WIRE == frame.MAX_COBS + 1 == 339


def test_crc_known_value():
    # CRC-16/CCITT-FALSE check value
    assert frame.crc16_ccitt(b"123456789") == 0x29B1


@pytest.mark.parametrize("name", sorted(frame.GOLDEN))
def test_golden_vectors(name):
    expected = frame.GOLDEN[name]()
    data = (VEC / f"wire_{name}.bin").read_bytes()
    assert frame.encode(expected) == data, "encoder output differs from the committed vector"
    assert frame.decode(data[:-1]) == expected


def test_crc_reject():
    wire = bytearray(frame.encode(frame.GOLDEN["ramp"]()))
    raw = bytearray(frame.cobs_decode(bytes(wire[:-1])))
    raw[20] ^= 0x01
    with pytest.raises(WireError) as e:
        frame.decode(frame.cobs_encode(bytes(raw)))
    assert e.value.code == "crc"


def test_bad_magic_and_size():
    raw = bytearray(frame.pack_raw(frame.GOLDEN["control"]()))
    raw[0] ^= 0xFF
    body = bytes(raw[:-2])
    raw = body + struct.pack("<H", frame.crc16_ccitt(body))
    with pytest.raises(WireError) as e:
        frame.decode(frame.cobs_encode(raw))
    assert e.value.code == "proto"
    with pytest.raises(WireError) as e:
        frame.decode(frame.cobs_encode(b"\x4b\x46\x01"))
    assert e.value.code == "size"


def _reseal(raw: bytes) -> bytes:
    """COBS block of a modified raw frame with its CRC recomputed, so only the modified field is wrong."""
    body = bytes(raw[:-2])
    return frame.cobs_encode(body + struct.pack("<H", frame.crc16_ccitt(body)))


@pytest.mark.parametrize(
    "offset, value, code",
    [
        (2, 2, "proto"),  # version 2
        (12, 159, "size"),  # n = 159 in a 160-sample frame
    ],
)
def test_header_field_reject(offset, value, code):
    raw = bytearray(frame.pack_raw(frame.GOLDEN["ramp"]()))
    assert frame.decode(_reseal(raw)) == frame.GOLDEN["ramp"](), "resealing alone keeps the frame valid"
    raw[offset] = value
    with pytest.raises(WireError) as e:
        frame.decode(_reseal(raw))
    assert e.value.code == code


def test_too_many_samples():
    # n = 161 with a length that matches it: only the n <= 160 check rejects the frame.
    n = frame.SAMPLES + 1
    raw = frame.HDR.pack(frame.MAGIC, frame.VERSION, frame.TYPE_AUDIO, 0, 0, n) + struct.pack(f"<{n}h", *range(1, n + 1))
    with pytest.raises(WireError) as e:
        frame.decode(_reseal(raw + b"\x00\x00"))
    assert e.value.code == "size"


def test_resync_after_garbage():
    good = [frame.GOLDEN["ramp"](), frame.GOLDEN["wrap"](), frame.GOLDEN["zeros"]()]
    stream = b"\x13\x37garbage\xff" * 3 + b"\x00" + frame.encode(good[0])
    stream += b"junk-without-delimiter" + frame.encode(good[1])  # corrupts good[1]: lost
    stream += frame.encode(good[2])
    dec = StreamDecoder()
    out = []
    for i in range(0, len(stream), 7):  # arbitrary chunking
        out += dec.feed(stream[i : i + 7])
    assert out == [good[0], good[2]]
    assert dec.stats["ok"] == 2
    assert dec.stats["bad"] >= 2


def test_truncated():
    wire = frame.encode(frame.GOLDEN["ramp"]())
    dec = StreamDecoder()
    assert dec.feed(wire[:100]) == []
    assert dec.feed(b"\x00") == []  # truncated frame ends at a delimiter: rejected
    assert dec.feed(wire) == [frame.GOLDEN["ramp"]()]


@pytest.mark.parametrize("name", sorted(frame.GOLDEN))
def test_golden_stream(name):
    # The stream buffer holds MAX_COBS bytes. dense is the largest valid block and must still decode.
    expected = frame.GOLDEN[name]()
    data = (VEC / f"wire_{name}.bin").read_bytes()
    if name == "dense":
        assert len(data) - 1 == frame.MAX_COBS
    dec = StreamDecoder()
    assert dec.feed(data) == [expected]
    assert dec.stats["ok"] == 1 and dec.stats["bad"] == 0


@pytest.mark.parametrize("name", sorted(frame.REJECTS))
def test_reject_class(name):
    block, code = frame.REJECTS[name]
    data = (VEC / f"wire_reject_{name}.bin").read_bytes()
    assert data == block + b"\x00"
    if name == "overrun":
        assert len(block) == frame.MAX_COBS + 1
    elif name in ("cap_then_truncated", "cap_bad_magic", "all_11"):
        assert len(block) == frame.MAX_COBS
    dec = StreamDecoder()
    assert dec.feed(data) == []
    got = {k: v for k, v in dec.stats.items() if v}
    assert got == {code: 1, "bad": 1}
    ramp = (VEC / "wire_ramp.bin").read_bytes()
    assert dec.feed(ramp) == [frame.GOLDEN["ramp"]()]
    assert dec.stats["ok"] == 1
    assert dec.stats[code] == 1 and dec.stats["bad"] == 1
