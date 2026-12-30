#!/usr/bin/env python3
"""MSM8974 LIQUID GPT repartition: drop `grow`, system -> 3 GiB, rest -> userdata.

Layout produced by `plan`:
  * partitions 1..11 (modem .. modemst2) keep their exact original LBA ranges
  * system   : 3 GiB, starts at the original system LBA
  * userdata : everything from system end to just before the relocated tail block
  * persist/cache/recovery/fsg/fsc/ssd are relocated to the end of the disk
  * `grow` is deleted

Only the primary GPT header/array and the (currently empty) backup copies are
rewritten. The protective MBR at LBA0 is preserved byte for byte.

Subcommands:
  plan    validate the layout and print an old-vs-new table (never touches disk)
  build   write new_gpt_primary.bin / new_gpt_backup.bin into --out
  verify  re-parse the built binaries and check CRC / overlap / bounds
"""

import argparse
import os
import struct
import sys
import uuid

SECTOR = 512
ENTRY_SIZE = 128
ENTRY_COUNT = 128
ARRAY_BYTES = ENTRY_SIZE * ENTRY_COUNT

ALIGN = 2048  # 1 MiB

TAIL_ORDER = ["persist", "cache", "recovery", "fsg", "fsc", "ssd"]


def align_up(v, a=ALIGN):
    return (v + a - 1) // a * a


def align_down(v, a=ALIGN):
    return v // a * a


class Entry:
    def __init__(self, idx, type_guid, unique_guid, first, last, attrs, name):
        self.idx = idx
        self.type_guid = type_guid
        self.unique_guid = unique_guid
        self.first = first
        self.last = last
        self.attrs = attrs
        self.name = name

    @property
    def sectors(self):
        return self.last - self.first + 1

    @classmethod
    def parse(cls, idx, raw):
        type_guid = uuid.UUID(bytes_le=raw[0:16])
        unique_guid = uuid.UUID(bytes_le=raw[16:32])
        first, last, attrs = struct.unpack_from("<QQQ", raw, 32)
        name = raw[56:128].decode("utf-16-le").split("\x00", 1)[0]
        return cls(idx, type_guid, unique_guid, first, last, attrs, name)

    def serialize(self):
        raw = bytearray(ENTRY_SIZE)
        raw[0:16] = self.type_guid.bytes_le
        raw[16:32] = self.unique_guid.bytes_le
        struct.pack_into("<QQQ", raw, 32, self.first, self.last, self.attrs)
        enc = self.name.encode("utf-16-le")
        assert len(enc) <= 72, self.name
        raw[56:56 + len(enc)] = enc
        return bytes(raw)


class Header:
    def __init__(self, raw):
        (self.sig, self.rev, self.hsize, self.crc, _reserved, self.current,
         self.backup, self.first_usable, self.last_usable) = struct.unpack_from(
            "<8sIIIIQQQQ", raw, 0)
        self.disk_guid = uuid.UUID(bytes_le=raw[56:72])
        self.entry_lba, self.num_entries, self.entry_size, self.array_crc = \
            struct.unpack_from("<QIII", raw, 72)

    def build(self):
        raw = bytearray(SECTOR)
        struct.pack_into("<8sIIIIQQQQ", raw, 0, self.sig, self.rev, 92, 0, 0,
                         self.current, self.backup, self.first_usable,
                         self.last_usable)
        raw[56:72] = self.disk_guid.bytes_le
        struct.pack_into("<QIII", raw, 72, self.entry_lba, self.num_entries,
                         self.entry_size, self.array_crc)
        struct.pack_into("<I", raw, 16, 0)
        hcrc = zcrc32(bytes(raw[:92]))
        struct.pack_into("<I", raw, 16, hcrc)
        self.crc = hcrc
        return bytes(raw)


def zcrc32(data):
    return _crc_table_crc(data)


def _crc_table_crc(data):
    global _TABLE
    try:
        _TABLE
    except NameError:
        tbl = []
        for i in range(256):
            c = i
            for _ in range(8):
                c = (c >> 1) ^ 0xEDB88320 if c & 1 else c >> 1
            tbl.append(c)
        _TABLE = tbl
    crc = 0xFFFFFFFF
    for b in data:
        crc = _TABLE[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def load_orig(gptdir):
    hdr_raw = open(os.path.join(gptdir, "gpt_hdr.bin"), "rb").read(SECTOR)
    arr_raw = open(os.path.join(gptdir, "gpt_entries.bin"), "rb").read()
    # gpt_entries.bin is the raw 16 KiB entry array (LBA2..33) followed by
    # stale bytes the dumper read past the array end; only the head matters.
    array = arr_raw[:ARRAY_BYTES]
    hdr = Header(hdr_raw)
    entries = []
    for i in range(hdr.num_entries):
        raw = array[i * ENTRY_SIZE:(i + 1) * ENTRY_SIZE]
        if not any(raw):
            continue
        entries.append(Entry.parse(i, raw))
    return hdr, entries


def build_layout(hdr, entries):
    byname = {e.name: e for e in entries}
    new = []

    # 1..11 untouched
    keep_fixed = ["modem", "sbl1", "dbi", "DDR", "aboot", "rpm", "boot", "tz",
                  "pad", "modemst1", "modemst2"]
    for nm in keep_fixed:
        new.append(byname[nm])

    # system -> exactly 3 GiB from its original start
    old_sys = byname["system"]
    sys_first = old_sys.first
    sys_last = sys_first + 3 * 1024 * 1024 * 1024 // SECTOR - 1
    new.append(Entry(old_sys.idx, old_sys.type_guid, old_sys.unique_guid,
                     sys_first, sys_last, old_sys.attrs, "system"))

    # tail block: the six small partitions, packed backwards against
    # last_usable so they can never run off the end of the disk.
    tail = []
    cursor = hdr.last_usable
    for nm in reversed(TAIL_ORDER):
        old = byname[nm]
        last = cursor
        first = last - old.sectors + 1
        assert first > hdr.first_usable, (nm, first)
        tail.append(Entry(old.idx, old.type_guid, old.unique_guid, first, last,
                          old.attrs, nm))
        cursor = first - 1
    tail.reverse()
    tail_start = tail[0].first

    # userdata: everything between system and the tail block
    old_data = byname["userdata"]
    data_first = sys_last + 1
    data_last = tail_start - 1
    new.append(Entry(old_data.idx, old_data.type_guid, old_data.unique_guid,
                     data_first, data_last, old_data.attrs, "userdata"))
    new.extend(tail)

    new.sort(key=lambda e: e.first)
    return new


def validate(hdr, orig, new):
    problems = []
    if len({e.name for e in new}) != len(new):
        problems.append("duplicate partition names")
    for a, b in zip(new, new[1:]):
        if a.last >= b.first:
            problems.append(f"overlap {a.name} -> {b.name}")
    for e in new:
        if e.first < hdr.first_usable:
            problems.append(f"{e.name} starts before first_usable")
        if e.last > hdr.last_usable:
            problems.append(f"{e.name} ends past last_usable")
        if e.sectors <= 0:
            problems.append(f"{e.name} has non-positive size")
    if "grow" in {e.name for e in new}:
        problems.append("grow still present")
    if len(new) != len(orig) - 1:
        problems.append(f"partition count {len(new)} != {len(orig) - 1}")
    return problems


def cmd_plan(args):
    hdr, orig = load_orig(args.gptdir)
    new = build_layout(hdr, orig)
    problems = validate(hdr, orig, new)
    old_by_name = {e.name: e for e in orig}
    print(f"disk guid   : {hdr.disk_guid}")
    print(f"last lba    : {hdr.backup}   last_usable: {hdr.last_usable}")
    print(f"first_usable: {hdr.first_usable}")
    print()
    hdrline = f"{'p':>2} {'name':10s} {'old LBA':>21s} {'new LBA':>21s} {'new size':>10s} {'delta':>9s}"
    print(hdrline)
    print("-" * len(hdrline))
    for e in new:
        o = old_by_name[e.name]
        delta = e.sectors - o.sectors
        mark = "" if delta == 0 else f"{delta:+d}"
        print(f"{e.idx + 1:2d} {e.name:10s} {o.first:9d}-{o.last:9d} "
              f"{e.first:9d}-{e.last:9d} {e.sectors * SECTOR // (1024 * 1024):9d}M {mark:>9s}")
    print()
    gone = [e for e in orig if e.name not in {n.name for n in new}]
    for e in gone:
        print(f"deleted: {e.name} LBA {e.first}-{e.last} "
              f"({e.sectors * SECTOR // (1024 * 1024)} MiB)")
    print()
    print("PROBLEMS:" if problems else "validation: OK (no overlaps, in bounds)")
    for p in problems:
        print("  - " + p)
    return 1 if problems else 0


def build_images(hdr, new):
    array = bytearray(ARRAY_BYTES)
    for e in new:
        array[e.idx * ENTRY_SIZE:(e.idx + 1) * ENTRY_SIZE] = e.serialize()
    arr_crc = zcrc32(bytes(array))

    primary = Header(b"EFI PART" + b"\x00" * (SECTOR - 8))
    primary.rev = hdr.rev
    primary.current = 1
    primary.backup = hdr.backup
    primary.first_usable = hdr.first_usable
    primary.last_usable = hdr.last_usable
    primary.disk_guid = hdr.disk_guid
    primary.entry_lba = 2
    primary.num_entries = ENTRY_COUNT
    primary.entry_size = ENTRY_SIZE
    primary.array_crc = arr_crc

    backup = Header(primary.build())
    backup.current = hdr.backup
    backup.backup = 1
    backup.entry_lba = hdr.backup - 32

    return primary.build(), bytes(array), backup.build(), bytes(array), arr_crc


def cmd_build(args):
    hdr, orig = load_orig(args.gptdir)
    new = build_layout(hdr, orig)
    problems = validate(hdr, orig, new)
    if problems:
        for p in problems:
            print("ERROR: " + p, file=sys.stderr)
        return 1
    p_hdr, p_arr, b_hdr, b_arr, arr_crc = build_images(hdr, new)
    os.makedirs(args.out, exist_ok=True)
    for name, data in (("new_gpt_primary.bin", p_hdr + p_arr),
                       ("new_gpt_backup.bin", b_arr + b_hdr)):
        path = os.path.join(args.out, name)
        with open(path, "wb") as f:
            f.write(data)
        print(f"wrote {path} ({len(data)} bytes)")
    print(f"entry array crc: 0x{arr_crc:08x}")
    return 0


def cmd_verify(args):
    ph = open(os.path.join(args.out, "new_gpt_primary.bin"), "rb").read(SECTOR)
    bh = open(os.path.join(args.out, "new_gpt_backup.bin"), "rb").read()
    hdr = Header(ph)
    problems = []
    if hdr.sig != b"EFI PART":
        problems.append("bad primary signature")
    stored = hdr.crc
    body = bytearray(ph[:hdr.hsize])
    struct.pack_into("<I", body, 16, 0)
    if zcrc32(bytes(body)) != stored:
        problems.append("primary header CRC mismatch")

    parr = open(os.path.join(args.out, "new_gpt_primary.bin"), "rb").read()[SECTOR:]
    if zcrc32(parr) != hdr.array_crc:
        problems.append("primary array CRC mismatch")

    b_hdr = Header(bh[-SECTOR:])
    b_arr = bh[:-SECTOR]
    if b_hdr.sig != b"EFI PART":
        problems.append("bad backup signature")
    body = bytearray(bh[-SECTOR:][:b_hdr.hsize])
    struct.pack_into("<I", body, 16, 0)
    if zcrc32(bytes(body)) != b_hdr.crc:
        problems.append("backup header CRC mismatch")
    if zcrc32(b_arr) != b_hdr.array_crc:
        problems.append("backup array CRC mismatch")
    if b_hdr.array_crc != hdr.array_crc:
        problems.append("primary/backup array differ")
    if b_hdr.current != 61071359 or b_hdr.entry_lba != 61071327:
        problems.append(f"backup placement wrong: lba={b_hdr.current} "
                        f"entries={b_hdr.entry_lba}")
    if hdr.last_usable != 61071326:
        problems.append("last_usable changed")

    entries = [Entry.parse(i, parr[i * ENTRY_SIZE:(i + 1) * ENTRY_SIZE])
               for i in range(ENTRY_COUNT)
               if any(parr[i * ENTRY_SIZE:(i + 1) * ENTRY_SIZE])]
    entries.sort(key=lambda e: e.first)
    for a, b in zip(entries, entries[1:]):
        if a.last >= b.first:
            problems.append(f"overlap {a.name}/{b.name}")
    for e in entries:
        if e.last > hdr.last_usable or e.first < hdr.first_usable:
            problems.append(f"{e.name} out of bounds")

    print(f"partitions: {len(entries)}")
    for e in entries:
        print(f"  {e.name:10s} {e.first:9d}-{e.last:9d} "
              f"{e.sectors * SECTOR // (1024 * 1024):6d} MiB")
    print("verify: OK" if not problems else "verify: FAILED")
    for p in problems:
        print("  - " + p)
    return 1 if problems else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "build", "verify"])
    ap.add_argument("--gptdir", default=r"H:\msm8974-dump\gpt")
    ap.add_argument("--out", default=r"H:\msm8974-dump\gpt\new")
    args = ap.parse_args()
    return {"plan": cmd_plan, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
