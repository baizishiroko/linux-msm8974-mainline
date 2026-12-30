#!/usr/bin/env python3
"""Full non-sparse flash of A12 raw image to p12 [0, 0xBFE00000) via in-RAM rescue."""
import os
import subprocess
import time
from pathlib import Path

ADB = r"D:\UotanToolbox_Windows_x64_3.5.0\Bin\platform-tools\adb.exe"
IMG = Path(r"G:\msm8974\out\liquid-a12-03\system-a12-liquid.raw.img")
SERIAL = "0123456789ABCDEF"
END_OFF = 0xBFE00000
CHUNK = 16 * 1024 * 1024
BATCH = 4


def arun(args, timeout=120):
    last = ""
    rc = 1
    for attempt in range(8):
        try:
            p = subprocess.run([ADB] + [str(a) for a in args],
                               capture_output=True, timeout=timeout)
            rc = p.returncode
            out = (p.stdout + p.stderr).decode("utf-8", "replace")
            if rc == 0 and "daemon not running" not in out.lower() and "cannot connect" not in out.lower():
                return out
            last = out
        except subprocess.TimeoutExpired as e:
            last = str(e)
        time.sleep(3)
    raise RuntimeError(f"adb failed rc={rc}: {args}\n{last}")


def main():
    t0 = time.time()
    print("checking rescue device...", flush=True)
    out = arun(["-s", SERIAL, "shell", "/sbin/lqblk pread /dev/block/mmcblk0p12 /dev/sb_chk.bin 0x0 0x1000"], timeout=30)
    print(out.strip(), flush=True)
    # Remove any leftover chunk files from earlier attempts
    arun(["-s", SERIAL, "shell",
          "rm /dev/pc_0.bin /dev/pc_1.bin /dev/pc_2.bin /dev/pc_3.bin 2>/dev/null; echo cleaned"], timeout=15)

    off = 0
    tmpdir = Path(r"G:\msm8974\tools\upgrade612\flash_chunks")
    tmpdir.mkdir(exist_ok=True)
    with IMG.open("rb") as f:
        while off < END_OFF:
            cmds = []
            for i in range(BATCH):
                if off >= END_OFF:
                    break
                want = min(CHUNK, END_OFF - off)
                f.seek(off)
                data = f.read(want)
                assert len(data) == want
                tmp = tmpdir / f"pc_{i}.tmp"
                tmp.write_bytes(data)
                rem = f"/dev/pc_{i}.bin"
                # Push with retry, then write and remove
                arun(["-s", SERIAL, "push", str(tmp), rem], timeout=120)
                tmp.unlink(missing_ok=True)
                cmds.append(f"/sbin/lqblk pwrite_rm /dev/block/mmcblk0p12 {rem} {hex(off)}")
                off += want
            for attempt in range(4):
                out = arun(["-s", SERIAL, "shell", "; ".join(cmds)], timeout=180)
                if out.count("pwrite ok") == len(cmds):
                    break
                print(f"batch retry at {hex(off)}: {out}", flush=True)
                time.sleep(3)
            else:
                raise RuntimeError(f"write failed at {hex(off)}: {out}")
            el = time.time() - t0
            print(f"[{el:6.1f}s] p12 {off >> 20}/{END_OFF >> 20} MiB ({100*off/END_OFF:.1f}%)", flush=True)

    for off in (0, 0x100000, 0x20000000, 0x40000000, 0x60000000, 0x80000000, 0xA0000000, 0xBF000000):
        arun(["-s", SERIAL, "shell", f"/sbin/lqblk pread /dev/block/mmcblk0p12 /dev/v_{off:x}.bin {hex(off)} 0x100000"], timeout=30)
        loc = tmpdir / f"v_{off:x}.bin"
        arun(["-s", SERIAL, "pull", f"/dev/v_{off:x}.bin", str(loc)], timeout=30)
        got = loc.read_bytes()
        loc.unlink(missing_ok=True)
        with IMG.open("rb") as f:
            f.seek(off)
            exp = f.read(0x100000)
        if got != exp:
            raise RuntimeError(f"VERIFY MISMATCH at {hex(off)}")
        print("verify ok", hex(off), flush=True)
    print("P12_FULL_FLASH_OK", flush=True)


if __name__ == "__main__":
    main()
