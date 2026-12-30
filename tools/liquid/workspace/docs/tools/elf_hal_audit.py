#!/usr/bin/env python3
"""Audit 32-bit ELF HAL modules and inventory dependency strings.

Only Python's standard library is used so this can run on the Windows host
without an Android NDK or third-party packages.
"""

from __future__ import annotations

import argparse
import csv
import json
import struct
from collections import Counter, defaultdict
from pathlib import Path


ELF_MAGIC = b"\x7fELF"
PT_DYNAMIC = 2
SHT_DYNAMIC = 6
SHT_DYNSYM = 11
SHT_SYMTAB = 2
DT_NEEDED = 1


def cstring(blob: bytes, offset: int) -> str:
    if offset < 0 or offset >= len(blob):
        return "<invalid:%d>" % offset
    end = blob.find(b"\0", offset)
    if end < 0:
        end = len(blob)
    return blob[offset:end].decode("ascii", errors="replace")


def parse_elf(path: Path) -> dict:
    data = path.read_bytes()
    if len(data) < 52 or data[:4] != ELF_MAGIC:
        return {"path": str(path), "error": "not an ELF file"}
    elf_class = data[4]
    endian = data[5]
    if elf_class != 1 or endian != 1:
        return {"path": str(path), "error": "expected little-endian ELF32"}

    unpack = lambda fmt, off: struct.unpack_from("<" + fmt, data, off)
    e_phoff = unpack("I", 28)[0]
    e_shoff = unpack("I", 32)[0]
    e_phentsize = unpack("H", 42)[0]
    e_phnum = unpack("H", 44)[0]
    e_shentsize = unpack("H", 46)[0]
    e_shnum = unpack("H", 48)[0]
    e_shstrndx = unpack("H", 50)[0]

    sections = []
    for index in range(e_shnum):
        off = e_shoff + index * e_shentsize
        values = struct.unpack_from("<IIIIIIIIII", data, off)
        sections.append(
            {
                "name_off": values[0],
                "type": values[1],
                "offset": values[4],
                "size": values[5],
                "link": values[6],
                "entsize": values[9],
            }
        )

    section_names = b""
    if 0 <= e_shstrndx < len(sections):
        sec = sections[e_shstrndx]
        section_names = data[sec["offset"] : sec["offset"] + sec["size"]]
    for sec in sections:
        sec["name"] = cstring(section_names, sec["name_off"])

    by_name = {sec["name"]: sec for sec in sections}
    dynstr = b""
    if ".dynstr" in by_name:
        sec = by_name[".dynstr"]
        dynstr = data[sec["offset"] : sec["offset"] + sec["size"]]

    needed = []
    dynamic = by_name.get(".dynamic")
    if dynamic:
        entry_size = dynamic["entsize"] or 8
        start = dynamic["offset"]
        end = start + dynamic["size"]
        for off in range(start, end, entry_size):
            tag, value = struct.unpack_from("<II", data, off)
            if tag == 0:
                break
            if tag == DT_NEEDED:
                needed.append(cstring(dynstr, value))

    symbols = []
    for sec in sections:
        if sec["type"] not in (SHT_DYNSYM, SHT_SYMTAB):
            continue
        strtab = b""
        if 0 <= sec["link"] < len(sections):
            linked = sections[sec["link"]]
            strtab = data[linked["offset"] : linked["offset"] + linked["size"]]
        entry_size = sec["entsize"] or 16
        start = sec["offset"]
        end = start + sec["size"]
        for off in range(start, end, entry_size):
            if off + 16 > len(data):
                break
            name_off, value, size, info, other, shndx = struct.unpack_from("<IIIBBH", data, off)
            name = cstring(strtab, name_off)
            if name:
                symbols.append(name)

    module_symbols = sorted(
        set(name for name in symbols if name == "HMI" or "HAL_MODULE_INFO" in name)
    )
    return {
        "path": str(path),
        "needed": needed,
        "hal_module_info_sym": "HMI" in symbols or "HAL_MODULE_INFO_SYM" in symbols,
        "hal_module_info_variants": module_symbols,
        "elf_class": elf_class,
        "machine": unpack("H", 18)[0],
    }


def inventory_report(path: Path) -> dict:
    rows = list(csv.DictReader(path.open(encoding="utf-8", newline="")))
    counts = Counter()
    by_class = defaultdict(Counter)
    paths = defaultdict(list)
    for row in rows:
        deps = [dep for dep in row["deps"].split("|") if dep]
        for dep in deps:
            counts[dep] += 1
            by_class[dep][row["class"]] += 1
            paths[dep].append(row["path"])
    return {
        "files": len(rows),
        "dependency_counts": dict(counts.most_common()),
        "dependency_by_class": {
            dep: dict(counter) for dep, counter in sorted(by_class.items())
        },
        "dependency_paths": {dep: sorted(items) for dep, items in paths.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[2]
    )
    parser.add_argument("--json", type=Path)
    parser.add_argument("--modules", nargs="*")
    args = parser.parse_args()

    root = args.root.resolve()
    vendor_root = root / "vendor" / "qcom" / "proprietary_v2"
    report = inventory_report(vendor_root / "inventory.csv")
    if args.modules:
        module_paths = [Path(value) for value in args.modules]
    else:
        module_paths = sorted((vendor_root / "lib" / "hw").glob("*.so"))
        module_paths += sorted((vendor_root / "vendor" / "lib" / "hw").glob("*.so"))
    report["hal_modules"] = [
        parse_elf(path if path.is_absolute() else root / path) for path in module_paths
    ]
    for module in report["hal_modules"]:
        module_path = Path(module["path"])
        try:
            module["path"] = module_path.relative_to(root).as_posix()
        except ValueError:
            module["path"] = module_path.as_posix()
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    else:
        print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
