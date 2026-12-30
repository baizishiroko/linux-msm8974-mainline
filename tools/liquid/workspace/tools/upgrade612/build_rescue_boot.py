#!/usr/bin/env python3
"""Build an in-RAM root rescue boot image from stock boot + stock p12 shell libs (never touches p7)."""
import gzip
import struct
import sys
from pathlib import Path

ROOT = Path("/mnt/g/msm8974")
sys.path.insert(0, str(ROOT / "tools"))
from pack_boot import pack_image, parse_image

STOCK_BOOT = ROOT / "out/backup/stock_boot.img"
STOCK_P12 = ROOT / "out/liquid-audit-20261228-0042/stock-readback/p12-system.bin"
OUT_DIR = ROOT / "out/upgrade-612-physical-03"


def read_cpio(raw):
    entries = []
    pos = 0
    while pos + 110 <= len(raw):
        magic = raw[pos:pos + 6]
        if magic not in (b"070701", b"070702"):
            break
        hdr = raw[pos:pos + 110].decode("ascii")
        ino = int(hdr[6:14], 16)
        mode = int(hdr[14:22], 16)
        uid = int(hdr[22:30], 16)
        gid = int(hdr[30:38], 16)
        nlink = int(hdr[38:46], 16)
        mtime = int(hdr[46:54], 16)
        fsize = int(hdr[54:62], 16)
        devmaj = int(hdr[62:70], 16)
        devmin = int(hdr[70:78], 16)
        rdevmaj = int(hdr[78:86], 16)
        rdevmin = int(hdr[86:94], 16)
        nsize = int(hdr[94:102], 16)
        pos += 110
        name = raw[pos:pos + nsize - 1].decode("utf-8", "replace")
        pos = (pos + nsize + 3) & ~3
        data = raw[pos:pos + fsize]
        pos = (pos + fsize + 3) & ~3
        entries.append((ino, mode, uid, gid, nlink, mtime, devmaj, devmin, rdevmaj, rdevmin, name, data))
        if name == "TRAILER!!!":
            break
    return entries


def write_cpio(entries):
    out = bytearray()

    def pad4():
        while len(out) % 4:
            out.append(0)

    ino = 1
    for e in entries:
        _, mode, uid, gid, nlink, mtime, devmaj, devmin, rdevmaj, rdevmin, name, data = e
        nb = name.encode("utf-8") + b"\0"
        fields = [ino, mode, uid, gid, nlink or 1, mtime, len(data), devmaj, devmin, rdevmaj, rdevmin, len(nb), 0]
        h = b"070701" + "".join(f"{v:08x}" for v in fields).encode("ascii")
        out += h + nb
        pad4()
        out += data
        pad4()
        ino += 1
    nb = b"TRAILER!!!\0"
    fields = [ino, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(nb), 0]
    out += b"070701" + "".join(f"{v:08x}" for v in fields).encode("ascii") + nb
    pad4()
    while len(out) % 512:
        out.append(0)
    return bytes(out)


def main():
    h, parts = parse_image(STOCK_BOOT)
    raw = gzip.decompress(parts[1])
    entries = read_cpio(raw)
    by_name = {e[10]: i for i, e in enumerate(entries)}
    max_ino = max(e[0] for e in entries) + 10

    def add_file(name, mode, data):
        nonlocal max_ino
        parts_n = name.split("/")
        for i in range(1, len(parts_n)):
            d = "/".join(parts_n[:i])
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

    # 1. Never mount p12 or userdata.
    add_file("fstab.qcom", 0o100640, b"")
    add_file("init.target.rc", 0o100750, b"on fs\n\non post-fs\n\non post-fs-data\n")

    # 2. default.prop -> insecure adbd running as root, USB adb only.
    prop = (
        "ro.secure=0\n"
        "ro.allow.mock.location=1\n"
        "ro.debuggable=1\n"
        "ro.adb.secure=0\n"
        "persist.sys.usb.config=adb\n"
    ).encode()
    add_file("default.prop", 0o100644, prop)

    # 3. Force sys.usb.config=adb and permissive SELinux via init.rc hooks.
    rc = entries[by_name["init.rc"]][11].decode("utf-8", "replace")
    rc = (
        "on early-init\n"
        "    mount rootfs rootfs / rw remount\n"
        "    mkdir /data 0771 root root\n"
        "    mkdir /cache 0771 root root\n"
        "    setprop sys.usb.config adb\n"
        "    setprop persist.sys.usb.config adb\n"
        "    setprop ro.secure 0\n"
        "    setprop ro.debuggable 1\n\n"
    ) + rc
    add_file("init.rc", 0o100750, rc.encode())

    # 4. Put static adbd in /sbin and /system/bin shell + linker + libc from stock p12 via debugfs.
    import subprocess
    for src, dsts in [
        ("/bin/linker", ["system/bin/linker"]),
        ("/bin/mksh", ["system/bin/mksh", "system/bin/sh"]),
        ("/bin/toolbox", ["system/bin/toolbox", "system/bin/cat", "system/bin/ls",
                          "system/bin/dd", "system/bin/chmod", "system/bin/mount",
                          "system/bin/umount", "system/bin/sync", "system/bin/rm",
                          "system/bin/getprop", "system/bin/setprop"]),
        ("/lib/libc.so", ["system/lib/libc.so"]),
        ("/mnt/g/msm8974/tools/upgrade612/lqblk", ["sbin/lqblk"]),
    ]:
        if src.startswith("/mnt/g/"):
            data = Path(src).read_bytes()
        else:
            subprocess.run(["debugfs", "-w", "-R", f"dump {src} /tmp/rescue_extract.bin", str(STOCK_P12)], check=True, capture_output=True)
            data = Path("/tmp/rescue_extract.bin").read_bytes()
        assert len(data) > 1000, f"empty extract for {src}"
        for dst in dsts:
            add_file(dst, 0o100755, data)

    cpio_gz = gzip.compress(write_cpio(entries), compresslevel=9)
    print("new ramdisk gz size:", len(cpio_gz))
    cmdline = h["cmdline"] + " androidboot.selinux=permissive selinux=0"
    out_path = OUT_DIR / "boot-rescue-ram.img"
    pack_image(
        kernel_path=STOCK_BOOT,  # placeholder replaced below
        ramdisk_path=None,
        dt_path=None,
        output_path=out_path,
        cmdline=cmdline,
        kernel_addr=h["kernel_addr"], ramdisk_addr=h["ramdisk_addr"], tags_addr=h["tags_addr"],
        page_size=h["page_size"],
        board_name=h["board_name"],
    ) if False else None

    # pack_image takes paths; write parts to temp files.
    (OUT_DIR / "rescue.kernel").write_bytes(parts[0])
    (OUT_DIR / "rescue.ramdisk.gz").write_bytes(cpio_gz)
    (OUT_DIR / "rescue.second").write_bytes(parts[2])
    (OUT_DIR / "rescue.dt").write_bytes(parts[3])
    # parts[4] in stock_boot.img is only zero padding to 16 MiB; omit it.
    pack_image(
        kernel_path=OUT_DIR / "rescue.kernel",
        ramdisk_path=OUT_DIR / "rescue.ramdisk.gz",
        dt_path=OUT_DIR / "rescue.dt",
        second_path=OUT_DIR / "rescue.second" if parts[2] else None,
        second_addr=h["second_addr"],
        output_path=out_path,
        cmdline=cmdline,
        kernel_addr=h["kernel_addr"], ramdisk_addr=h["ramdisk_addr"], tags_addr=h["tags_addr"],
        page_size=h["page_size"],
        board_name=h["board_name"],
    )
    hh, pp = parse_image(out_path)
    assert hh["id_matches_payload"]
    print("RESCUE_IMG_OK:", out_path, out_path.stat().st_size)


if __name__ == "__main__":
    main()
