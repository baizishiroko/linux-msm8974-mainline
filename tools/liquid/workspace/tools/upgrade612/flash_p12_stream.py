#!/usr/bin/env python3
import argparse
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import liquid_target as target

IMG = Path(r"G:\msm8974\out\liquid-a12-05\system-a12-liquid.raw.img")
RESCUE = Path(r"G:\msm8974\out\upgrade-612-physical-03\boot-rescue-ram.img")
END_OFF = 0xBFE00000
ALWAYS_UNTIL = 0x60000000


def _q(s):
    return "'" + s.replace("'", "'\\''") + "'"


def run(args, timeout=60):
    return target.run(args, timeout=timeout)


def wait_fastboot(timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        serial = target.liquid_fb_serial()
        if serial:
            rc, out = run([target.FB, "-s", serial, "getvar", "product"], timeout=8)
            if rc == 0 and "MSM8974" in out:
                return serial
        time.sleep(1)
    raise RuntimeError("verified LIQUID fastboot did not appear")


def wait_rescue_adb(timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        for tid, _serial, _state in target.adb_transports():
            if target.identify_adb(tid) != "liquid_3.4":
                continue
            rc, out = run(
                [target.ADB, "-t", tid, "shell",
                 "/sbin/lqblk pread /dev/block/mmcblk0p12 /dev/sb_probe.bin 0x400 0x400"],
                timeout=8,
            )
            if rc == 0 and "pread ok" in out:
                return tid
        time.sleep(1)
    raise RuntimeError("LIQUID rescue ADB did not appear")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--image", type=Path, default=IMG)
    ap.add_argument("--rescue", type=Path, default=RESCUE)
    args = ap.parse_args()
    assert args.image.is_file() and args.image.stat().st_size >= END_OFF
    assert args.rescue.is_file()

    current = target.find_liquid("any")
    if current and current[0] == "adb":
        run([target.ADB, "-t", current[1], "reboot", "bootloader"], timeout=10)
    ser_fb = wait_fastboot()
    rc, out = run([target.FB, "-s", ser_fb, "boot", str(args.rescue)], timeout=90)
    assert rc == 0, "rescue fastboot boot failed"
    print("rescue boot sent", flush=True)

    tid = wait_rescue_adb()
    print("verified LIQUID rescue ADB online", flush=True)

    def sh(cmd, t=60):
        return run([target.ADB, "-t", tid, "shell", cmd], timeout=t)

    rc, out = sh("/sbin/lqblk pread /dev/block/mmcblk0p12 /dev/sb.bin 0x400 0x400")
    assert rc == 0 and "pread ok" in out, "lqblk p12 probe failed"
    print("p12 probe ok", flush=True)

    CHUNK = 16 * 1024 * 1024
    BATCH = 4
    tmpdir = Path(__file__).parent / "flash_chunks"
    tmpdir.mkdir(exist_ok=True)
    t1 = time.time()
    written_bytes = 0
    skipped_bytes = 0
    with args.image.open("rb") as f:
        off = 0
        while off < END_OFF:
            lines = []
            for i in range(BATCH):
                if off >= END_OFF:
                    break
                want = min(CHUNK, END_OFF - off)
                f.seek(off)
                data = f.read(want)
                if off >= ALWAYS_UNTIL and not any(data):
                    skipped_bytes += len(data)
                    off += want
                    continue
                tmp = tmpdir / f"pc_{i}.tmp"
                tmp.write_bytes(data)
                rem = f"/dev/lq_c{i}.bin"
                rc, out = run([target.ADB, "-t", tid, "push", str(tmp), rem], timeout=90)
                assert rc == 0, f"push failed at {hex(off)}"
                tmp.unlink(missing_ok=True)
                lines.append(f"/sbin/lqblk pwrite_rm /dev/block/mmcblk0p12 {rem} {hex(off)} || exit 1")
                written_bytes += len(data)
                off += want
            if not lines:
                print(f"all-zero skipped through {off >> 20} MiB in {time.time()-t1:.0f}s", flush=True)
                continue
            script = "; ".join(lines)
            rc, out = sh(script, t=120)
            if rc != 0 or out.count("pwrite ok") != len(lines):
                raise RuntimeError(f"write batch failed at {hex(off)} rc={rc}: {out}")
            print(f"p12 {off >> 20} MiB / {END_OFF >> 20} MiB (written {written_bytes >> 20}, skipped {skipped_bytes >> 20}) in {time.time()-t1:.0f}s", flush=True)

    # Verify 4 random/mapped offsets match image.
    for off in (0, 0x100000, 0x40000000, 0x80000000):
        sh(f"/sbin/lqblk pread /dev/block/mmcblk0p12 /dev/v_{off:x}.bin {hex(off)} 0x100000")
        loc = tmpdir / f"vv_{off:x}.bin"
        rc, out = run([target.ADB, "-t", tid, "pull", f"/dev/v_{off:x}.bin", str(loc)], timeout=30)
        assert rc == 0, f"pull failed at {hex(off)}"
        got = loc.read_bytes()
        loc.unlink(missing_ok=True)
        with args.image.open("rb") as f:
            f.seek(off)
            exp = f.read(0x100000)
        assert got == exp, f"mismatch at {hex(off)}"
        print(f"verify ok {hex(off)}", flush=True)
    print("P12_STREAM_FLASH_OK", flush=True)


if __name__ == "__main__":
    main()
