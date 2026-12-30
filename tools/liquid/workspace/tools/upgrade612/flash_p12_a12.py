#!/usr/bin/env python3
"""Flash A12 raw image into LIQUID mmcblk0p12 via stock 4.3 root, preserving last 4 MiB."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import dev

IMG = Path(r"G:\msm8974\out\liquid-a12-03\system-a12-liquid.raw.img")
END_OFF = 0xBFE00000  # leave last 4 MiB untouched for lq6d logs
CHUNK = 16 * 1024 * 1024
BATCH = 4
ALWAYS_WRITE_UNTIL = 0x60000000  # 1.5 GiB covers all stock 1 GiB ext4 data and backup superblocks


def main():
    ser = dev.adb_serial()
    assert ser, "msm8974 adb not online"
    print("target adb serial:", ser, flush=True)
    dev.adb(["push", r"G:\msm8974\tools\upgrade612\lqblk", "/data/local/tmp/lqblk"], timeout=60)
    dev.push_root_script("chmod 0755 /data/local/tmp/lqblk\n")

    # Confirm p12 size and current stock superblock before touching it.
    rc, out = dev.push_root_script(
        "/data/local/tmp/lqblk pread /dev/block/mmcblk0p12 /data/local/tmp/sb.bin 0x400 0x400\n"
    )
    print("pread sb:", out.strip(), flush=True)
    dev.adb(["pull", "/data/local/tmp/sb.bin", r"G:\msm8974\tools\upgrade612\sb_before.bin"], timeout=30)
    sb = Path(r"G:\msm8974\tools\upgrade612\sb_before.bin").read_bytes()
    assert sb[0x38:0x3a] == b"\x53\xef", "p12 superblock magic mismatch"

    f = IMG.open("rb")
    t0 = time.time()
    off = 0
    written_bytes = 0
    skipped_bytes = 0
    while off < END_OFF:
        batch = []
        script_lines = []
        for i in range(BATCH):
            if off >= END_OFF:
                break
            want = min(CHUNK, END_OFF - off)
            f.seek(off)
            data = f.read(want)
            if off >= ALWAYS_WRITE_UNTIL and not any(data):
                skipped_bytes += len(data)
                off += want
                continue
            remote = f"/data/local/tmp/lq_c{i}.bin"
            local_tmp = Path(rf"G:\msm8974\tools\upgrade612\lq_c{i}.tmp")
            local_tmp.write_bytes(data)
            dev.adb(["push", str(local_tmp), remote], timeout=90)
            local_tmp.unlink(missing_ok=True)
            script_lines.append(f"/data/local/tmp/lqblk pwrite /dev/block/mmcblk0p12 {remote} {hex(off)} || exit 1\n")
            script_lines.append(f"rm -f {remote}\n")
            written_bytes += len(data)
            off += want
            batch.append(off)

        if script_lines:
            rc, out = dev.push_root_script("".join(script_lines))
            if rc != 0 or "pwrite ok" not in out:
                raise RuntimeError(f"flash failed near {hex(off)}: rc={rc}\n{out}")
        done_mb = (off) / (1024 * 1024)
        el = time.time() - t0
        print(f"progress: {done_mb:.0f} MiB / {END_OFF // (1024*1024)} MiB, written={written_bytes >> 20} MiB, skipped={skipped_bytes >> 20} MiB, elapsed={el:.0f}s", flush=True)

    # Spot-check readback via block device.
    checks = [0, 0x100000, 0x40000000, 0x80000000]
    for c in checks:
        rc, out = dev.push_root_script(
            f"/data/local/tmp/lqblk pread /dev/block/mmcblk0p12 /data/local/tmp/v.bin {hex(c)} 0x100000\n"
        )
        local_v = Path(rf"G:\msm8974\tools\upgrade612\v_{c:x}.bin")
        dev.adb(["pull", "/data/local/tmp/v.bin", str(local_v)], timeout=30)
        got = local_v.read_bytes()
        local_v.unlink(missing_ok=True)
        f.seek(c)
        exp = f.read(0x100000)
        assert got == exp, f"readback mismatch at {hex(c)}"
        print(f"verify ok at {hex(c)}", flush=True)

    dev.push_root_script("rm -f /data/local/tmp/v.bin /data/local/tmp/sb.bin\nsync\n")
    print("FLASH_P12_A12_DONE", flush=True)


if __name__ == "__main__":
    main()
