#!/usr/bin/env python3
"""Build an Android sparse image using only the chunk types msm8974 aboot accepts.

aboot (lk/app/aboot/sparse.c, 2013) implements exactly CHUNK_TYPE_RAW (0xCAC1)
and CHUNK_TYPE_DONT_CARE (0xCAC3). It aborts with "Unknown chunk type" on the
Fill (0xCAC2) and CRC32 (0xCAC4) chunks that fastboot 30 and newer emit when
they auto-sparse a raw image, which is why "fastboot flash" fails on this
device with "remote: Unknown chunk type".

Zero runs become DONT_CARE so nothing travels over USB for them; ext4 never
depends on the contents of unallocated blocks, so stale media bytes are
harmless. Pass --no-skip-zero to push every block through as RAW instead.
The source is streamed block by block, so multi-gigabyte images work.
"""

import argparse
import os
import struct

MAGIC = 0xED26FF3A
CHUNK_RAW = 0xCAC1
CHUNK_DONT_CARE = 0xCAC3


def chunkify(f, total_blks, blk, skip_zero, max_blocks):
    zero = bytes(blk)
    pos = 0
    while pos < total_blks:
        cur = f.read(blk)
        if len(cur) < blk:
            cur += b"\x00" * (blk - len(cur))
        n = 1
        is_zero = skip_zero and cur == zero
        while pos + n < total_blks and n < max_blocks:
            nxt = f.read(blk)
            if len(nxt) < blk:
                nxt += b"\x00" * (blk - len(nxt))
            if (skip_zero and nxt == zero) != is_zero:
                f.seek(-blk, os.SEEK_CUR)
                break
            cur += nxt
            n += 1
        if is_zero:
            yield CHUNK_DONT_CARE, n, b""
        else:
            yield CHUNK_RAW, n, cur
        pos += n


def build(src, dst, blk=4096, skip_zero=True, max_blocks=4096):
    total_blks = (os.path.getsize(src) + blk - 1) // blk
    with open(src, "rb") as f, open(dst, "wb") as out:
        out.write(struct.pack("<IHHHHIIII", MAGIC, 1, 0, 28, 12, blk,
                              total_blks, 0, 0))
        chunks = 0
        payload = 0
        for ctype, n, data in chunkify(f, total_blks, blk, skip_zero,
                                       max_blocks):
            out.write(struct.pack("<HHII", ctype, 0, n, 12 + len(data)))
            if data:
                out.write(data)
            chunks += 1
            payload += len(data)
        out.seek(0)
        out.write(struct.pack("<IHHHHIIII", MAGIC, 1, 0, 28, 12, blk,
                              total_blks, chunks, 0))
    return total_blks, chunks, payload


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--blk", type=int, default=4096)
    ap.add_argument("--max-blocks", type=int, default=4096)
    ap.add_argument("--no-skip-zero", action="store_true")
    args = ap.parse_args()
    tb, nc, wb = build(args.src, args.dst, args.blk, not args.no_skip_zero,
                       args.max_blocks)
    print("blocks=%d chunks=%d payload=%d out=%d"
          % (tb, nc, wb, os.path.getsize(args.dst)))
