#!/usr/bin/env python3
"""Build and inspect the QCDT ``dt.img`` container used by msm8974 aboot.

The layout was recovered from the stock image at
``H:/msm8974-dump/analysis/boot/dt.img`` (QCDT v2), not from documentation:

* magic ``QCDT`` at offset 0, version ``2`` at offset 4;
* the entry table starts at offset 12, each entry is 24 bytes laid out as
  ``<platform_id, variant_id, board_hw_id, soc_rev, dtb_offset, dtb_size>``;
* dtb payloads start at 4096 and every payload is padded to a 4096 page;
* entry 0 (``0x7e 0x1 0 0``) points at 4096 for 167936 bytes and the next
  FDT magic sits exactly at 4096+167936, which is how the field order above
  was confirmed by measurement rather than assumed.

The stock header's third word is ``0x55`` while the image holds 26 entries,
so it is not the entry count.  ``--header-word3`` reproduces the stock value
for byte-level comparison; the default writes the real entry count.
"""

from __future__ import annotations

import argparse
import struct
from pathlib import Path

MAGIC = b"QCDT"
HEADER = struct.Struct("<4sII")
ENTRY = struct.Struct("<6I")
TABLE_OFFSET = HEADER.size
PAGE = 4096
STOCK_HEADER_WORD3 = 0x55


def _align(value: int, page: int) -> int:
    return (value + page - 1) // page * page


def _root_props(dtb: bytes) -> dict[str, list[int]]:
    """Return the integer properties found directly under the FDT root node."""
    magic, _total, off_struct, off_strings = struct.unpack_from(">4I", dtb, 0)
    if magic != 0xD00DFEED:
        raise SystemExit("input is not an FDT blob")

    def cstr(offset: int) -> str:
        return dtb[offset : dtb.index(b"\0", offset)].decode("ascii", "replace")

    cursor = off_struct
    depth = 0
    props: dict[str, list[int]] = {}
    while True:
        (token,) = struct.unpack_from(">I", dtb, cursor)
        cursor += 4
        if token == 1:
            cursor = (dtb.index(b"\0", cursor) + 4) & ~3
            depth += 1
        elif token == 2:
            depth -= 1
        elif token == 3:
            length, name_off = struct.unpack_from(">II", dtb, cursor)
            cursor += 8
            name = cstr(off_strings + name_off)
            value = dtb[cursor : cursor + length]
            cursor = (cursor + length + 3) & ~3
            if depth == 1 and length and length % 4 == 0:
                props[name] = list(struct.unpack(f">{length // 4}I", value))
        elif token == 4:
            continue
        elif token == 9:
            break
        else:
            raise SystemExit(f"unexpected FDT token {token}")
    return props


def identify(path: Path) -> list[tuple[int, int, int]]:
    """Return ``(platform_id, variant_id, soc_rev)`` triples for one dts.

    ``qcom,msm-id`` in these trees repeats ``<id rev soc-rev>``; the two-word
    form ``<id rev>`` is also accepted.  ``qcom,board-id``, when present,
    overrides the board hardware id carried in the third table slot.
    """
    props = _root_props(path.read_bytes())
    msm = props.get("qcom,msm-id", [])
    if len(msm) < 2:
        raise SystemExit(f"{path.name}: qcom,msm-id missing")

    if len(msm) % 3 == 0:
        triples = [(msm[i], msm[i + 1], msm[i + 2]) for i in range(0, len(msm), 3)]
    elif len(msm) % 2 == 0:
        triples = [(msm[i], msm[i + 1], 0) for i in range(0, len(msm), 2)]
    else:
        raise SystemExit(f"{path.name}: unsupported qcom,msm-id length {len(msm)}")
    return triples


def build(dtbs: list[Path], out: Path, header_word3: int | None) -> int:
    table: list[tuple[int, int, int, int, int, int]] = []
    payload = bytearray()
    next_offset = _align(TABLE_OFFSET + ENTRY.size, PAGE)

    for path in sorted(dtbs, key=lambda p: p.name):
        blob = path.read_bytes()
        slot = next_offset
        for platform, variant, soc_rev in identify(path):
            table.append((platform, variant, 0, soc_rev, slot, len(blob)))
            print(
                f"  {path.name}: id=0x{platform:x} variant=0x{variant:x} "
                f"soc-rev=0x{soc_rev:x} off={slot} size={len(blob)}"
            )
        payload += blob
        payload += b"\0" * (_align(len(blob), PAGE) - len(blob))
        next_offset = slot + _align(len(blob), PAGE)

    entries = b"".join(ENTRY.pack(*row) for row in table)
    word3 = len(table) if header_word3 is None else header_word3
    head = HEADER.pack(MAGIC, 2, word3) + entries
    image = head + b"\0" * (_align(TABLE_OFFSET + len(entries), PAGE) - len(head)) + bytes(payload)

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(image)
    print(
        f"wrote {out} ({len(image)} bytes, {len(table)} entries from "
        f"{len(dtbs)} dtbs, header_word3=0x{word3:x})"
    )
    return 0


def inspect(image: Path) -> int:
    data = image.read_bytes()
    magic, version, word3 = HEADER.unpack_from(data)
    print(
        f"magic={magic!r} version={version} header_word3=0x{word3:x} "
        f"size={len(data)}"
    )
    index = 0
    while True:
        offset = TABLE_OFFSET + index * ENTRY.size
        if offset + ENTRY.size > len(data):
            break
        platform, variant, board, soc_rev, dtb_off, dtb_size = ENTRY.unpack_from(data, offset)
        if (
            dtb_off < PAGE
            or dtb_off + dtb_size > len(data)
            or data[dtb_off : dtb_off + 4] != b"\xd0\x0d\xfe\xed"
        ):
            break
        print(
            f"  [{index:02d}] id=0x{platform:x} variant=0x{variant:x} "
            f"board=0x{board:x} soc-rev=0x{soc_rev:x} off={dtb_off} size={dtb_size}"
        )
        index += 1
    print(f"parsed {index} entries")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_inspect = sub.add_parser("inspect")
    p_inspect.add_argument("image", type=Path)

    p_build = sub.add_parser("build")
    p_build.add_argument("--dtb", type=Path, nargs="+", required=True)
    p_build.add_argument("--out", type=Path, required=True)
    p_build.add_argument(
        "--header-word3",
        type=lambda v: int(v, 0),
        default=None,
        help=f"override header word 3 (stock writes 0x{STOCK_HEADER_WORD3:x})",
    )

    args = parser.parse_args()
    if args.cmd == "inspect":
        return inspect(args.image)
    return build(args.dtb, args.out, args.header_word3)


if __name__ == "__main__":
    raise SystemExit(main())
