#!/usr/bin/env python3
"""Flash A12 raw image to p12 using a private adb server port (immune to other processes' adb kill-server)."""
import os
import subprocess
import sys
import time
from pathlib import Path

ADB = r"D:\UotanToolbox_Windows_x64_3.5.0\Bin\platform-tools\adb.exe"
FB = r"D:\UotanToolbox_Windows_x64_3.5.0\Bin\platform-tools\fastboot.exe"
PORT = "5037"
ENV = dict(os.environ, ANDROID_ADB_SERVER_PORT=PORT)
IMG = Path(r"G:\msm8974\out\liquid-a12-03\system-a12-liquid.raw.img")
RESCUE_IMG = r"G:\msm8974\out\upgrade-612-physical-03\boot-rescue-ram.img"
END_OFF = 0xBFE00000
ALWAYS_UNTIL = 0x60000000


def arun(args, timeout=60, check=True):
    last = ""
    for attempt in range(6):
        try:
            p = subprocess.run([ADB] + [str(a) for a in args],
                               capture_output=True, timeout=timeout)
            out = (p.stdout + p.stderr).decode("utf-8", "replace")
            if p.returncode == 0 and "could not" not in out.lower() and "daemon" not in out.lower():
                return 0, out
            last = out
        except subprocess.TimeoutExpired as e:
            last = str(e)
            break
        time.sleep(2 + attempt)
    out = last
    if check and p.returncode != 0:
        raise RuntimeError(f"adb failed rc={p.returncode}: {args}\n{out}")
    return 1, out


def get_adb_serial(timeout_s=0):
    end = time.time() + timeout_s
    while True:
        _, out = arun(["devices"], check=False)
        for l in out.splitlines()[1:]:
            ps = l.split()
            if len(ps) == 2 and ps[1] == "device" and ps[0] != "DEVICE_SERIAL_REQUIRED":
                return ps[0]
        if time.time() >= end:
            return None
        time.sleep(1)


def get_fb_serial(timeout_s=0):
    end = time.time() + timeout_s
    while True:
        p = subprocess.run([FB, "devices"], capture_output=True, timeout=15)
        for l in p.stdout.decode().splitlines():
            ps = l.split()
            if len(ps) == 2 and ps[1] == "fastboot" and ps[0] != "DEVICE_SERIAL_REQUIRED":
                return ps[0]
        if time.time() >= end:
            return None
        time.sleep(1)


def main():
    resume_off = int(sys.argv[1], 0) if len(sys.argv) > 1 else 0
    subprocess.run([ADB, "start-server"], capture_output=True, timeout=30)
    s = get_adb_serial(3)
    if not s:
        # reboot to bootloader from default adb if needed, or from fb
        fser = get_fb_serial(2)
        if not fser:
            subprocess.run([ADB, "reboot", "bootloader"], capture_output=True, timeout=15)
            fser = get_fb_serial(30)
        assert fser, "no fastboot"
        subprocess.run([FB, "-s", fser, "boot", RESCUE_IMG], capture_output=True, timeout=60, check=True)
        s = get_adb_serial(60)
    assert s, "no rescue adb"
    print("rescue adb on private server:", s, flush=True)
    time.sleep(1)
    rc, out = arun(["-s", s, "shell", "/sbin/lqblk pread /dev/block/mmcblk0p12 /dev/sb.bin 0x400 0x400"])
    print("lqblk check:", out.strip(), flush=True)

    CHUNK = 16 * 1024 * 1024
    BATCH = 4
    t1 = time.time()
    written = 0
    skipped = 0
    with IMG.open("rb") as f:
        off = resume_off
        while off < END_OFF:
            cmds = []
            for i in range(BATCH):
                if off >= END_OFF:
                    break
                want = min(CHUNK, END_OFF - off)
                f.seek(off)
                data = f.read(want)
                if off >= ALWAYS_UNTIL and not any(data):
                    skipped += len(data)
                    off += want
                    continue
                tmp = Path(rf"G:\msm8974\tools\upgrade612\priv_c{i}.tmp")
                tmp.write_bytes(data)
                rem = f"/dev/pc_{i}.bin"
                arun(["-s", s, "push", str(tmp), rem], timeout=90)
                tmp.unlink(missing_ok=True)
                cmds.append(f"/sbin/lqblk pwrite_rm /dev/block/mmcblk0p12 {rem} {hex(off)}")
                written += len(data)
                off += want
            if cmds:
                for attempt in range(3):
                    try:
                        rc, out = arun(["-s", s, "shell", "; ".join(cmds)], timeout=120)
                        if rc == 0 and out.count("pwrite ok") == len(cmds):
                            break
                    except Exception as e:
                        print("retry batch:", e, flush=True)
                    time.sleep(2)
                else:
                    raise RuntimeError(f"batch failed near {hex(off)}")
            print(f"p12 {off >> 20}/{END_OFF >> 20} MiB, written={written >> 20} MiB skipped={skipped >> 20} MiB, {time.time()-t1:.0f}s", flush=True)

    for off in (0, 0x100000, 0x40000000, 0x80000000, 0xBF000000):
        arun(["-s", s, "shell", f"/sbin/lqblk pread /dev/block/mmcblk0p12 /dev/v.bin {hex(off)} 0x100000"])
        loc = Path(rf"G:\msm8974\tools\upgrade612\priv_v_{off:x}.bin")
        arun(["-s", s, "pull", "/dev/v.bin", str(loc)], timeout=30)
        got = loc.read_bytes()
        loc.unlink(missing_ok=True)
        with IMG.open("rb") as f:
            f.seek(off)
            exp = f.read(0x100000)
        assert got == exp, f"mismatch at {hex(off)}"
        print("verify ok", hex(off), flush=True)
    print("P12_PRIVATE_FLASH_OK", flush=True)


if __name__ == "__main__":
    main()
