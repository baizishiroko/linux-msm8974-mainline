#!/usr/bin/env python3
"""Emit an aboot-compatible sparse image from a whole-buffer read.

The 9p mount used to reach /mnt/f makes per-block reads and seeks painfully
slow, so this variant slurps the source once and walks it in memory. Only use
it for images that fit comfortably in RAM (the 1 GiB userdata seed does).
"""

import sys
import struct

MAGIC = 0xED26FF3A
CHUNK_RAW = 0xCAC1
CHUNK_DONT_CARE = 0xCAC3


def main(src, dst, blk=4096, max_blks=4096):
    with open(src, "rb") as f:
        data = f.read()
    if len(data) % blk:
        data += b"\x00" * (blk - len(data) % blk)
    total = len(data) // blk
    zero = bytes(blk)

    chunks = []
    pos = 0
    while pos < total:
        if data[pos * blk:(pos + 1) * blk] == zero:
            n = 1
            while (pos + n < total and n < max_blks
                   and data[(pos + n) * blk:(pos + n + 1) * blk] == zero):
                n += 1
            chunks.append((CHUNK_DONT_CARE, n, b""))
        else:
            n = 1
            while (pos + n < total and n < max_blks
                   and data[(pos + n) * blk:(pos + n + 1) * blk] != zero):
                n += 1
            chunks.append((CHUNK_RAW, n, data[pos * blk:(pos + n) * blk]))
        pos += n

    with open(dst, "wb") as out:
        out.write(struct.pack("<IHHHHIIII", MAGIC, 1, 0, 28, 12, blk,
                              total, len(chunks), 0))
        payload = 0
        for ctype, n, body in chunks:
            out.write(struct.pack("<HHII", ctype, 0, n, 12 + len(body)))
            if body:
                out.write(body)
            payload += len(body)
    print("total=%d chunks=%d payload=%d" % (total, len(chunks), payload))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
