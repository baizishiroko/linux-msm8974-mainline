#!/usr/bin/env python3
"""Build a clean in-RAM rescue boot image for LIQUID (never mounts p12/userdata, working shell, lqblk)."""
import re
import struct
import subprocess
import sys
import gzip
from pathlib import Path

ROOT = Path("/mnt/g/msm8974")
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools/upgrade612"))
from pack_boot import pack_image, parse_image
from build_rescue_boot import read_cpio, write_cpio

STOCK_BOOT = ROOT / "out/backup/stock_boot.img"
STOCK_P12 = ROOT / "out/liquid-audit-20261228-0042/stock-readback/p12-system.bin"
OUT_DIR = ROOT / "out/upgrade-612-physical-03"


def elf_deps(data):
    # minimal ELF32 little-endian parser for PT_INTERP and DT_NEEDED
    if data[:4] != b"\x7fELF" or data[4] != 1:
        return None, []
    e_phoff = struct.unpack_from("<I", data, 28)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", data, 42)
    interp = None
    dyn_off, dyn_sz = 0, 0
    str_off = 0
    segs = []
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        p_type, p_offset, p_vaddr, _, p_filesz, _, _, _ = struct.unpack_from("<8I", data, off)
        segs.append((p_type, p_offset, p_vaddr, p_filesz))
        if p_type == 3:
            interp = data[p_offset:p_offset + p_filesz].rstrip(b"\0").decode()
        elif p_type == 2:
            dyn_off, dyn_sz = p_offset, p_filesz
    needed = []
    if dyn_off:
        for o in range(dyn_off, dyn_off + dyn_sz, 8):
            tag, val = struct.unpack_from("<iI", data, o)
            if tag == 0:
                break
            if tag == 5:
                for p_type, p_offset, p_vaddr, p_filesz in segs:
                    if p_type == 1 and p_vaddr <= val < p_vaddr + p_filesz:
                        str_off = p_offset + (val - p_vaddr)
                        break
            if tag == 1:
                needed.append(val)
    out = []
    for n in needed:
        end = data.index(b"\0", str_off + n)
        out.append(data[str_off + n:end].decode())
    return interp, out


def dump_p12(path):
    out = subprocess.run(["debugfs", "-R", f"dump {path} /tmp/clean_rescue_extract.bin", str(STOCK_P12)],
                         capture_output=True)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.decode())
    return Path("/tmp/clean_rescue_extract.bin").read_bytes()


def main():
    h, parts = parse_image(STOCK_BOOT)
    entries = read_cpio(gzip.decompress(parts[1]))
    by_name = {e[10]: i for i, e in enumerate(entries)}
    max_ino = max(e[0] for e in entries) + 10

    def add_file(name, mode, data):
        nonlocal max_ino
        for i in range(1, len(name.split("/"))):
            d = "/".join(name.split("/")[:i])
            if d not in by_name:
                by_name[d] = len(entries)
                entries.append((max_ino, 0o40755, 0, 0, 2, 0, 0, 0, 0, 0, d, b""))
                max_ino += 1
        e = (max_ino, mode, 0, 0, 1, 0, 0, 0, 0, 0, name, data)
        max_ino += 1
        if name in by_name:
            entries[by_name[name]] = e
        else:
            by_name[name] = len(entries)
            entries.append(e)

    # Completely neutralize partition mounting and hardware init scripts
    add_file("fstab.qcom", 0o100644, b"")
    add_file("fstab", 0o100644, b"")
    add_file("init.target.rc", 0o100750, b"")
    add_file("init.qcom.rc", 0o100750, b"""on early-init
    write /sys/class/android_usb/android0/iSerial ${ro.serialno}
""")
    add_file("init.qcom.usb.rc", 0o100750, b"")
    add_file("init.trace.rc", 0o100750, b"")

    # Use static lqblk (already proven) + busybox-like toolbox from stock p12
    lqblk = (ROOT / "tools/upgrade612/lqblk").read_bytes()
    interp, deps = elf_deps(lqblk)
    print("lqblk interp:", interp, "deps:", deps)
    add_file("sbin/lqblk", 0o100755, lqblk)

    # Extract static / dynamic bins and their shared libs from stock p12
    for src, dst in [
        ("/bin/linker", "system/bin/linker"),
        ("/bin/mksh", "system/bin/mksh"),
        ("/bin/mksh", "system/bin/sh"),
        ("/bin/toolbox", "system/bin/toolbox"),
        ("/sbin/adbd", "sbin/adbd"),
    ]:
        data = dump_p12(src) if src.startswith("/bin/") or src.startswith("/sbin/") else Path(src).read_bytes()
        interp, deps = elf_deps(data)
        print(f"{src}: interp={interp} deps={deps}")
        add_file(dst, 0o100755, data)

    # Pull all needed shared libraries from stock p12 /lib or /system/lib
    queue = list(dump_p12(f"/{p}")[0:0] for p in [])  # no-op
    # Recursive shared library closure from binaries and previously dumped libs
    blobs = [e[11] for e in entries if e[10] in ("sbin/adbd", "system/bin/mksh", "system/bin/toolbox")]
    seen_libs = set()
    while blobs:
        bdata = blobs.pop(0)
        _, deps = elf_deps(bdata)
        for lib in deps:
            if lib in seen_libs or lib == "ld-linux.so.3":
                continue
            seen_libs.add(lib)
            for d in (f"/lib/{lib}", f"/system/lib/{lib}"):
                try:
                    ld = dump_p12(d)
                    if len(ld) > 100 and ld[:4] == b"\x7fELF":
                        add_file(f"system/lib/{lib}", 0o100644, ld)
                        add_file(f"lib/{lib}", 0o100644, ld)
                        blobs.append(ld)
                        break
                except Exception:
                    pass
    print("bundled libs:", sorted(seen_libs))

    for tool in ("cat", "ls", "dd", "chmod", "mount", "umount", "sync", "rm", "getprop", "setprop", "id", "mkdir", "ln", "echo"):
        add_file(f"system/bin/{tool}", 0o100755, entries[by_name["system/bin/toolbox"]][11])

    add_file("default.prop", 0o100644, (
        "ro.secure=0\nro.debuggable=1\nro.adb.secure=0\n"
        "persist.sys.usb.config=adb\nro.hardware=qcom\n"
    ).encode())

    # Minimal init.rc that never mounts /system, /data, /cache
    init_rc = b"""on early-init
    mount rootfs rootfs / rw remount
    mkdir /data 0771 root root
    mkdir /cache 0771 root root
    setprop sys.usb.config adb
    setprop persist.sys.usb.config adb
    setprop ro.secure 0
    setprop ro.debuggable 1
    setprop ro.serialno 71c1a120

on init
    export PATH /sbin:/system/bin:/system/xbin
    export LD_LIBRARY_PATH /system/lib:/lib

on post-fs-data
    write /sys/class/android_usb/android0/enable 0
    write /sys/class/android_usb/android0/idVendor 18d1
    write /sys/class/android_usb/android0/idProduct D002
    write /sys/class/android_usb/android0/functions adb
    write /sys/class/android_usb/android0/enable 1
    setprop sys.usb.state adb

on property:sys.usb.config=adb
    write /sys/class/android_usb/android0/enable 0
    write /sys/class/android_usb/android0/idVendor 18d1
    write /sys/class/android_usb/android0/idProduct D002
    write /sys/class/android_usb/android0/functions adb
    write /sys/class/android_usb/android0/enable 1
    start adbd
    setprop sys.usb.state adb

service adbd /sbin/adbd
    class core
    socket adbd stream 660 system system
    disabled
    seclabel u:r:adbd:s0

"""
    add_file("init.rc", 0o100750, init_rc)
    add_file("init.usb.rc", 0o100750, b"")

    cpio_gz = gzip.compress(write_cpio(entries), compresslevel=9)
    out_path = OUT_DIR / "boot-rescue-clean.img"
    (OUT_DIR / "clean_rescue.kernel").write_bytes(parts[0])
    (OUT_DIR / "clean_rescue.ramdisk.gz").write_bytes(cpio_gz)
    (OUT_DIR / "clean_rescue.dt").write_bytes(parts[3])
    cmdline = h["cmdline"] + " androidboot.serialno=71c1a120 selinux=0"
    pack_image(
        kernel_path=OUT_DIR / "clean_rescue.kernel",
        ramdisk_path=OUT_DIR / "clean_rescue.ramdisk.gz",
        dt_path=OUT_DIR / "clean_rescue.dt",
        second_path=OUT_DIR / "rescue.second" if parts[2] else None,
        second_addr=h["second_addr"],
        output_path=out_path,
        cmdline=cmdline,
        kernel_addr=h["kernel_addr"], ramdisk_addr=h["ramdisk_addr"], tags_addr=h["tags_addr"],
        page_size=h["page_size"], board_name=h["board_name"],
    )
    hh, _ = parse_image(out_path)
    assert hh["id_matches_payload"]
    print("CLEAN_RESCUE_OK", out_path, out_path.stat().st_size)


if __name__ == "__main__":
    main()
