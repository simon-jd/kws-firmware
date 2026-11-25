"""Wire format shared by both input paths (mirror of lib/kwscore/include/kws/frame_wire.h).

Raw frame, little-endian:
    u16 magic 0x464B | u8 version 1 | u8 type | u32 seq | u32 t_host_us | u16 n | i16 pcm[n] | u16 crc
crc = CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) over all previous bytes.
On the wire the raw frame is COBS-encoded and terminated by a single 0x00.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

MAGIC = 0x464B
VERSION = 1
TYPE_AUDIO = 1
TYPE_CONTROL = 2
SAMPLES = 160
HDR = struct.Struct("<HBBIIH")  # 14 bytes
MAX_RAW = HDR.size + 2 * SAMPLES + 2  # 336
MAX_WIRE = MAX_RAW + (MAX_RAW + 253) // 254 + 1  # COBS overhead + delimiter = 339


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


def cobs_decode(data: bytes) -> bytes:
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        code = data[i]
        if code == 0:
            raise WireError("cobs", f"zero code at {i}")
        block = data[i + 1 : i + code]
        if len(block) != code - 1 or 0 in block:
            raise WireError("cobs", f"truncated block at {i}")
        out += block
        i += code
        if code != 0xFF and i < n:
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
    raw = cobs_decode(cobs)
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
    """Byte-stream decoder: splits on 0x00, drops bad blocks, resynchronises at the next delimiter."""

    def __init__(self):
        self.buf = bytearray()
        self.overflow = False
        self.stats = {"ok": 0, "bad": 0, "crc": 0, "proto": 0, "size": 0, "cobs": 0, "overflow": 0}

    def feed(self, data: bytes) -> list:
        out = []
        for b in data:
            if b != 0:
                if len(self.buf) < MAX_WIRE:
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
