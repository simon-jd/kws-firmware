#!/usr/bin/env python3
"""Upload a signed MCUboot image over SMP (the shell transport on the MCU-Link VCOM) to image 0's secondary slot.

smpmgr's upload stops at the first request that gets no reply. On the board some requests get none while the
application prints its result lines on the same UART (docs/results/m3.md), so this uploader sends the same offset
again after --timeout seconds, up to --retries times in a row. Zephyr's image management answers a request at an
offset other than its own with its own offset and takes no data, so a request whose data arrived but whose reply
was lost costs one round trip and nothing else. Offset 0 starts a new upload (the device erases what the image
needs, about 10 s on the board), so the first request has a long timeout, resends included.

    python scripts/smp_upload.py --port <tty> [--baudrate 115200] [--timeout 2] [--retries 5] \
        [--logfile build/logs/smp.log] <zephyr.signed.bin>

Prints one line per resend and a summary; exit 0 when the device has the whole image (and, when it reports one,
its hash of the data matches), 1 otherwise.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from hashlib import sha256

FIRST_TIMEOUT_S = 40.0


class UploadFailed(Exception):
    pass


async def upload(send, image: bytes, timeout: float, retries: int, note=print, progress=None) -> int:
    """Send `image` from offset 0 until the device's offset is its length; return the number of resends.

    On every advancing reply, progress(offset, size) runs before the next request is sent.
    `send(off, timeout_s)` sends the request at `off` and returns the device's next offset; it raises
    TimeoutError when no reply comes and UploadFailed on an error reply. A timeout, or a reply that does not move
    the offset forward, is followed by a request at the device's last known offset; more than `retries` of them
    in a row fail the upload.
    """
    off, resends, row = 0, 0, 0
    while off != len(image):
        try:
            nxt = await send(off, FIRST_TIMEOUT_S if off == 0 else timeout)
        except TimeoutError:
            reason = f"no reply at offset {off}"
        else:
            if not 0 <= nxt <= len(image):
                raise UploadFailed(f"device offset {nxt} outside the image ({len(image)} B)")
            if nxt > off:
                off, row = nxt, 0
                if progress is not None:
                    progress(off, len(image))
                continue
            reason, off = f"offset {off} does not advance (device: {nxt})", nxt
        row += 1
        resends += 1
        if row > retries:
            raise UploadFailed(f"{reason} after {retries} resends")
        note(f"smp_upload: {reason}, resend {row} of {retries}")
    return resends


async def upload_image(image: bytes, port: str, baud: int, timeout: float, retries: int, note=print, progress=None):
    """Return the number of resends after transferring and checking a signed image."""
    from smpclient import SMPClient
    from smpclient.generics import error
    from smpclient.requests.image_management import ImageUploadWrite
    from smpclient.transport.serial import SMPSerialTransport

    digest = sha256(image).digest()
    last = {}
    async with SMPClient(SMPSerialTransport(baudrate=baud), port) as client:

        async def send(off: int, timeout_s: float) -> int:
            first = off == 0
            req = ImageUploadWrite(off=off, data=b"", image=0 if first else None, len=len(image) if first else None,
                                   sha=digest if first else None, upgrade=False if first else None)
            # smpclient 7.4's own upload() sizes each chunk with this method; it is not part of its public API.
            rsp = await client.request(client._maximize_upload_packet(req, image), timeout_s=timeout_s)
            if error(rsp):
                raise UploadFailed(f"device error at offset {off}: {rsp}")
            if rsp.off is None:
                raise UploadFailed(f"no offset in the reply at offset {off}: {rsp}")
            last["match"] = getattr(rsp, "match", None)
            return rsp.off

        n = await upload(send, image, timeout, retries, note, progress)
    if last.get("match") is False:
        raise UploadFailed("the device's hash of the uploaded data does not match the file")
    return n


async def _main(args) -> int:
    with open(args.image, "rb") as f:
        image = f.read()
    t0 = time.monotonic()
    try:
        n = await upload_image(image, args.port, args.baudrate, args.timeout, args.retries,
                               note=lambda message: print(message, flush=True))
    except UploadFailed as exc:
        print(f"smp_upload: FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"smp_upload: {len(image)} B in {time.monotonic() - t0:.1f} s, {n} resends")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--port", required=True)
    p.add_argument("--baudrate", type=int, default=115200)
    p.add_argument("--timeout", type=float, default=2.0, help="seconds to wait for a reply (not the first)")
    p.add_argument("--retries", type=int, default=5, help="resends in a row before giving up")
    p.add_argument("--logfile", default=None, help="append smpclient's log here")
    p.add_argument("image")
    args = p.parse_args()
    if args.logfile:
        logging.basicConfig(filename=args.logfile, level=logging.INFO,
                            format="%(asctime)s - %(levelname)s - %(name)s - %(message)s")
    return asyncio.run(_main(args))


if __name__ == "__main__":
    sys.exit(main())
