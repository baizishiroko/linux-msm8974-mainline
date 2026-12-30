#!/usr/bin/env python3
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import dev

IMG = Path(r"G:\msm8974\out\liquid-a12-03\system-a12-liquid.raw.img")
END_OFF = 0xBFE00000
ALWAYS_UNTIL = 0x60000000


def _q(s):
    return "'" + s.replace("'", "'\\''") + "'"


def main():
    dev.run([dev.ADB, "reboot", "bootloader"], check=False)
    ser_fb = dev.fb_serial(timeout_s=30)
    # If rescue image already running (not in adb/fastboot msm8974), still reboot to bootloader via its serial
    if not ser_fb:
        rc, out = dev.run([dev.ADB, "devices"], check=False)
        for line in out.splitlines()[1:]:
            ps = line.split()
            if len(ps) == 2 and ps[1] == "device" and ps[0] != "DEVICE_SERIAL_REQUIRED":
                dev.run([dev.ADB, "-s", ps[0], "reboot", "bootloader"], check=False)
                break
        ser_fb = dev.fb_serial(timeout_s=30)
    assert ser_fb, "fastboot did not appear"
    rc, out = dev.fb(["getvar", "product"], check=False, serial=ser_fb)
    assert "MSM8974" in out, out
    rc, out = dev.fb(["boot", str(Path(r"G:\msm8974\out\upgrade-612-physical-03\boot-rescue-ram.img"))],
                     timeout=90, check=False, serial=ser_fb)
    assert rc == 0, out
    print("rescue boot sent", flush=True)

    t0 = time.time()
    s = None
    # kill-server once so stale offline entries clear
    dev.run([dev.ADB, "kill-server"], check=False)
    time.sleep(2)
    while time.time() - t0 < 60:
        rc, out = dev.run([dev.ADB, "devices"], check=False)
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) == 2 and parts[1] == "device" and parts[0] != "DEVICE_SERIAL_REQUIRED":
                s = parts[0]
                break
        if s:
            break
        time.sleep(1)
    assert s, "rescue adb did not come up"
    print("rescue adb online:", s, flush=True)
    time.sleep(2)

    def sh(cmd, t=60):
        return dev.run([dev.ADB, "-s", s, "shell", cmd], timeout=t, check=False)

    print("check lqblk:", sh("/sbin/lqblk pread /dev/block/mmcblk0p12 /dev/sb.bin 0x400 0x400")[1].strip(), flush=True)

    CHUNK = 16 * 1024 * 1024
    BATCH = 4
    t1 = time.time()
    written_bytes = 0
    skipped_bytes = 0
    with IMG.open("rb") as f:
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
                tmp = Path(rf"G:\msm8974\tools\upgrade612\pc_{i}.tmp")
                tmp.write_bytes(data)
                rem = f"/dev/lq_c{i}.bin"
                dev.run([dev.ADB, "-s", s, "push", str(tmp), rem], timeout=90)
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
        loc = Path(rf"G:\msm8974\tools\upgrade612\vv_{off:x}.bin")
        dev.run([dev.ADB, "-s", s, "pull", f"/dev/v_{off:x}.bin", str(loc)], timeout=30)
        got = loc.read_bytes()
        loc.unlink(missing_ok=True)
        with IMG.open("rb") as f:
            f.seek(off)
            exp = f.read(0x100000)
        assert got == exp, f"mismatch at {hex(off)}"
        print(f"verify ok {hex(off)}", flush=True)
    print("P12_STREAM_FLASH_OK", flush=True)


if __name__ == "__main__":
    main()
