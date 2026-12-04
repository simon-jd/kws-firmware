"""Wire format shared by both input paths (mirror of lib/kwscore/include/kws/frame_wire.h).

Raw frame, little-endian:
    u16 magic 0x464B | u8 version 1 | u8 type | u32 seq | u32 t_host_us | u16 n | i16 pcm[n] | u16 crc
crc = CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) over all previous bytes.
On the wire the raw frame is COBS-encoded and terminated by a single 0x00.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from . import constants

MAGIC = 0x464B
VERSION = 1
TYPE_AUDIO = 1
TYPE_CONTROL = 2
SAMPLES = constants.FRAME_SAMPLES
HDR = struct.Struct("<HBBIIH")  # 14 bytes
MAX_RAW = HDR.size + 2 * SAMPLES + 2  # 336
MAX_COBS = MAX_RAW + (MAX_RAW + 253) // 254  # 338, kws_wire_rx.buf (KWS_WIRE_MAX_COBS)
MAX_WIRE = MAX_COBS + 1  # 339, COBS block plus the 0x00 delimiter (KWS_WIRE_MAX)


class WireError(ValueError):
    def __init__(self, code: str, msg: str = ""):
        super().__init__(f"{code}: {msg}" if msg else code)
        self.code = code  # "cobs" | "size" | "proto" | "crc"


@dataclass(frozen=True)
class Frame:
    type: int
    seq: int
    t_host_us: int
    pcm: list = field(default_factory=list)

    def __eq__(self, other):
        return (
            isinstance(other, Frame)
            and (self.type, self.seq, self.t_host_us) == (other.type, other.seq, other.t_host_us)
            and list(self.pcm) == list(other.pcm)
        )


def crc16_ccitt(data: bytes, crc: int = 0xFFFF) -> int:
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def cobs_encode(data: bytes) -> bytes:
    out = bytearray([0])
    code_idx, code = 0, 1
    for b in data:
        if b == 0:
            out[code_idx] = code
            code_idx, code = len(out), 1
            out.append(0)
        else:
            out.append(b)
            code += 1
            if code == 0xFF:
                out[code_idx] = code
                code_idx, code = len(out), 1
                out.append(0)
    out[code_idx] = code
    return bytes(out)


def cobs_decode(data: bytes, cap: int | None = None) -> bytes:
    """Mirror of kws_cobs_decode. Same loop, same order of checks.

    A code of 0, a block that runs past the end, or a zero byte inside a block is 'cobs'
    (-EILSEQ). Writing a byte that would pass `cap` is 'size' (-EMSGSIZE). `cap` None is uncapped.
    """
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        code = data[i]
        i += 1
        if code == 0 or i + code - 1 > n:
            raise WireError("cobs", f"bad block at {i - 1}")
        for _ in range(1, code):
            b = data[i]
            i += 1
            if b == 0:
                raise WireError("cobs", "zero in block")
            if cap is not None and len(out) >= cap:
                raise WireError("size", "cap")
            out.append(b)
        if code != 0xFF and i < n:
            if cap is not None and len(out) >= cap:
                raise WireError("size", "cap")
            out.append(0)
    return bytes(out)


def pack_raw(f: Frame) -> bytes:
    pcm = list(f.pcm)
    if len(pcm) > SAMPLES:
        raise ValueError("too many samples")
    body = HDR.pack(MAGIC, VERSION, f.type, f.seq & 0xFFFFFFFF, f.t_host_us & 0xFFFFFFFF, len(pcm))
    body += struct.pack(f"<{len(pcm)}h", *pcm)
    return body + struct.pack("<H", crc16_ccitt(body))


def encode(f: Frame) -> bytes:
    return cobs_encode(pack_raw(f)) + b"\x00"


def decode(cobs: bytes) -> Frame:
    """Decode one COBS block (without the 0x00 delimiter)."""
    # Same order as kws_wire_decode: COBS capped at MAX_RAW, then short, magic/version, n/length, crc.
    raw = cobs_decode(cobs, cap=MAX_RAW)
    if len(raw) < HDR.size + 2:
        raise WireError("size", f"{len(raw)} bytes")
    magic, ver, typ, seq, t_us, n = HDR.unpack_from(raw)
    if magic != MAGIC or ver != VERSION:
        raise WireError("proto", f"magic {magic:#06x} version {ver}")
    if n > SAMPLES or len(raw) != HDR.size + 2 * n + 2:
        raise WireError("size", f"n={n} len={len(raw)}")
    (crc,) = struct.unpack_from("<H", raw, len(raw) - 2)
    if crc16_ccitt(raw[:-2]) != crc:
        raise WireError("crc")
    pcm = list(struct.unpack_from(f"<{n}h", raw, HDR.size))
    return Frame(type=typ, seq=seq, t_host_us=t_us, pcm=pcm)


class StreamDecoder:
    """Byte-stream decoder: splits on 0x00, drops bad blocks, resynchronises at the next delimiter.

    One block is buffered up to MAX_COBS bytes, matching kws_wire_rx.buf. A further non-zero byte
    sets overflow and the next delimiter counts it. stats keys mirror the C counters: ok, crc,
    proto, size, cobs, and overflow (C: overrun). bad is their sum, as kws_wire_rx_bad().
    """

    def __init__(self):
        self.buf = bytearray()
        self.overflow = False
        self.stats = {"ok": 0, "bad": 0, "crc": 0, "proto": 0, "size": 0, "cobs": 0, "overflow": 0}

    def feed(self, data: bytes) -> list:
        out = []
        for b in data:
            if b != 0:
                if len(self.buf) < MAX_COBS:
                    self.buf.append(b)
                else:
                    self.overflow = True
                continue
            if self.overflow:
                self.stats["overflow"] += 1
                self.stats["bad"] += 1
            elif self.buf:
                try:
                    out.append(decode(bytes(self.buf)))
                    self.stats["ok"] += 1
                except WireError as e:
                    self.stats[e.code] += 1
                    self.stats["bad"] += 1
            self.buf.clear()
            self.overflow = False
        return out


def _ramp() -> Frame:
    return Frame(TYPE_AUDIO, 0, 0, [((i * 205 - 16384 + 32768) % 65536) - 32768 for i in range(SAMPLES)])


def _wrap() -> Frame:
    return Frame(TYPE_AUDIO, 0xFFFFFFFF, 0xFFFFFFFF, [(0, 32767, -32768)[i % 3] for i in range(SAMPLES)])


def _zeros() -> Frame:
    return Frame(TYPE_AUDIO, 0x01000100, 1234567, [0] * SAMPLES)


def _dense() -> Frame:
    # No zero byte from the pcm on: a 322-byte nonzero run exercises the COBS 0xFF (254-byte) block.
    return Frame(TYPE_AUDIO, 0x01020304, 0x05060708, [((0x0101 * (i + 1) + 32768) % 65536) - 32768 for i in range(SAMPLES)])


def _control() -> Frame:
    return Frame(TYPE_CONTROL, 7, 10000, [])


# Golden vectors: tests/vectors/wire_<name>.bin; the C ztest builds the same frames.
GOLDEN = {"ramp": _ramp, "dense": _dense, "wrap": _wrap, "zeros": _zeros, "control": _control}


def _cobs_groups(code: int, count: int) -> bytes:
    """`count` COBS groups: the code byte, then code-1 data bytes of 0x11."""
    return (bytes([code]) + b"\x11" * (code - 1)) * count


def _reject_crc() -> bytes:
    # One payload byte flipped in the ramp frame. Header, length and COBS stay valid; the CRC does not.
    raw = bytearray(cobs_decode(encode(_ramp())[:-1]))
    raw[20] ^= 0x01
    return cobs_encode(bytes(raw))


def _reject_proto() -> bytes:
    # Magic byte flipped in the control frame, CRC resealed, so only magic/version is wrong.
    raw = bytearray(pack_raw(_control()))
    raw[0] ^= 0xFF
    body = bytes(raw[:-2])
    return cobs_encode(body + struct.pack("<H", crc16_ccitt(body)))


# COBS blocks without the trailing 0x00, and the class kws_wire_rx_feed counts for each.
# overflow is the C counter overrun. The classes are those of frame_wire.c.
REJECTS = {
    # 339 non-zero bytes: one past kws_wire_rx.buf, counted at the delimiter.
    "overrun": (b"\x11" * (MAX_COBS + 1), "overflow"),
    # The 20th group fills the 336-byte raw cap; the truncated 0x05 is never read (-EMSGSIZE).
    "cap_then_truncated": (_cobs_groups(0x11, 19) + bytes([0x0E]) + b"\x11" * 13 + bytes([0x05]), "size"),
    # Well formed, 337 raw bytes, magic 0x1111. The cap fails before the magic check.
    "cap_bad_magic": (_cobs_groups(0x11, 19) + bytes([0x0F]) + b"\x11" * 14, "size"),
    # Exactly MAX_COBS. The 20th group is truncated while the output is still 323 bytes: cobs, not size.
    "all_11": (b"\x11" * MAX_COBS, "cobs"),
    "truncated": (b"\x05\x01\x02", "cobs"),
    # Code byte 4, two data bytes: the block ends one byte early. truncated (code 5) is two
    # bytes early, so a bound of `> n + 1` still rejects it and this block is what catches that.
    "one_short": (b"\x04\x01\x02", "cobs"),
    # Valid COBS of 4 raw bytes, shorter than the 16-byte header plus CRC.
    "short": (b"\x05\x01\x02\x03\x04", "size"),
    "crc": (_reject_crc(), "crc"),
    "proto": (_reject_proto(), "proto"),
}
