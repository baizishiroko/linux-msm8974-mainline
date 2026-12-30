#!/usr/bin/env python3
"""Boot 6.12 v5 via fastboot boot, capture USB CDC serial (VID_0525 only) + ADB,
then pull persistent DDR log regions (0x7e100000..0x7e700000) via RAM rescue."""
import os
import subprocess
import threading
import time
from pathlib import Path

import serial
import serial.tools.list_ports as lp

ADB = r"D:\UotanToolbox_Windows_x64_3.5.0\Bin\platform-tools\adb.exe"
FB = r"D:\UotanToolbox_Windows_x64_3.5.0\Bin\platform-tools\fastboot.exe"
RESCUE_IMG = r"G:\msm8974\out\upgrade-612-physical-03\boot-rescue-ram.img"
V5_IMG = r"G:\msm8974\out\upgrade-612-physical-03\boot-612-v5h.img"
OUT_DIR = Path(r"G:\msm8974\out\upgrade-612-physical-03")
IGNORED_SERIALS = set(filter(None, os.environ.get("LIQUID_IGNORED_SERIALS", "").split(",")))
LIQUID_FB_SERIAL = None  # auto-detected by product==MSM8974

stop_flag = threading.Event()
serial_log_path = OUT_DIR / "v5h_usb_serial.log"


def list_vid0525_ports():
    res = []
    for p in lp.comports():
        hwid = p.hwid or ""
        if p.vid == 0x0525 and p.pid == 0xA4A7:
            res.append((p.device, p.description or ""))
    return res


def serial_worker():
    opened = {}
    failed = {}
    with serial_log_path.open("ab", buffering=0) as logf:
        while not stop_flag.is_set():
            for dev, desc in list_vid0525_ports():
                if dev in opened:
                    continue
                if time.time() - failed.get(dev, 0) < 5:
                    continue
                try:
                    s = serial.Serial(dev, 115200, timeout=0.2, write_timeout=1)
                    s.dtr = True
                    opened[dev] = s
                    logf.write(f"\n=== OPENED {dev} ({desc}) at {time.time():.2f} ===\n".encode())
                    print(f"[SERIAL] opened {dev} ({desc})", flush=True)
                except Exception as e:
                    failed[dev] = time.time()
                    print(f"[SERIAL] open failed {dev}: {e}", flush=True)
            for dev, s in list(opened.items()):
                try:
                    data = s.read(65536)
                    if data:
                        logf.write(data)
                except Exception as e:
                    logf.write(f"\n=== CLOSED {dev}: {e} ===\n".encode())
                    print(f"[SERIAL] closed {dev}: {e}", flush=True)
                    try:
                        s.close()
                    except Exception:
                        pass
                    del opened[dev]
            time.sleep(0.2)
        for s in opened.values():
            try:
                s.close()
            except Exception:
                pass


def run_cmd(args, timeout=30):
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")
    except Exception as e:
        return -1, str(e)


def adb_devices():
    rc, out = run_cmd([ADB, "devices"])
    res = {}
    for line in out.splitlines()[1:]:
        ps = line.split()
        if len(ps) == 2 and ps[1] in ("device", "recovery", "sideload") and ps[0] not in IGNORED_SERIALS:
            res[ps[0]] = ps[1]
    return res


def liquid_fb_devices():
    """Return fastboot serials ONLY for LIQUID (product MSM8974)."""
    rc, out = run_cmd([FB, "devices"])
    res = []
    for line in out.splitlines():
        ps = line.split()
        if len(ps) == 2 and ps[1] == "fastboot" and ps[0] not in IGNORED_SERIALS:
            s = ps[0]
            _, prod = run_cmd([FB, "-s", s, "getvar", "product"], timeout=5)
            if "MSM8974" in prod.upper() or "LIQUID" in prod.upper():
                res.append(s)
            else:
                print("[FB] ignoring non-LIQUID fastboot device", flush=True)
    return res


def ensure_liquid_fb():
    fs = liquid_fb_devices()
    if len(fs) > 1:
        raise RuntimeError("Multiple LIQUID fastboot targets; refusing ambiguous selection")
    if fs:
        return fs[0]
    adbs = adb_devices()
    for s in list(adbs.keys()):
        if s == "0123456789ABCDEF":
            rc, model = run_cmd([ADB, "-s", s, "shell",
                                 'read model < /sys/devices/system/soc/soc0/hw_platform; echo "$model"'], timeout=5)
            if rc != 0 or "LIQUID" not in model.upper():
                raise RuntimeError("Rescue ADB identity did not match LIQUID")
            run_cmd([ADB, "-s", s, "reboot", "bootloader"], timeout=10)
            time.sleep(3)
    t0 = time.time()
    while time.time() - t0 < 30:
        fs = liquid_fb_devices()
        if len(fs) > 1:
            raise RuntimeError("Multiple LIQUID fastboot targets")
        if fs:
            return fs[0]
        time.sleep(1)
    raise RuntimeError("LIQUID did not enter fastboot")


def pull_persistent_logs(tag):
    print(f"[RESCUE] booting in-RAM rescue to read persistent logs ({tag})...", flush=True)
    fser = ensure_liquid_fb()
    rc, out = run_cmd([FB, "-s", fser, "boot", RESCUE_IMG], timeout=60)
    print("[RESCUE] fastboot boot rc:", rc, out.strip(), flush=True)
    if rc != 0:
        return False
    t0 = time.time()
    ok = False
    while time.time() - t0 < 40:
        adbs = adb_devices()
        if "0123456789ABCDEF" in adbs:
            # Probe responsiveness
            rc, o = run_cmd([ADB, "-s", "0123456789ABCDEF", "shell", "/sbin/lqblk"], timeout=5)
            if rc == 0 and "usage" in o.lower():
                ok = True
                break
        time.sleep(1)
    if not ok:
        print("[RESCUE] rescue ADB not responding yet, restarting adb server once...", flush=True)
        run_cmd(["powershell", "-NoProfile", "-Command",
                 "Get-Process adb -ErrorAction SilentlyContinue | Stop-Process -Force"], timeout=10)
        time.sleep(2)
        run_cmd([ADB, "start-server"], timeout=10)
        t1 = time.time()
        while time.time() - t1 < 25:
            if "0123456789ABCDEF" in adb_devices():
                ok = True
                break
            time.sleep(1)
        if not ok:
            print("[RESCUE] rescue ADB still did not respond", flush=True)
            return False
    time.sleep(1)
    s = "0123456789ABCDEF"
    # Read 8 MiB contiguous starting at 0x7e100000:
    #   +0x000000..0x100000 : lqram
    #   +0x100000..0x200000 : free/trace region
    #   +0x200000..0x240000 : USB trace (0x7e300000 is +0x200000)
    #   +0x300000..0x700000 : lqr2 4MiB (0x7e400000)
    #   +0x500000..0x600000 : lqlog (0x7e800000)
    # Split into 2 MiB chunks to avoid /dev 16MB tmpfs pressure
    chunks = [
        ("lqr", 0x7e100000, 0x100000),
        ("usb_tr", 0x7e280000, 0x80000),
        ("lqr2", 0x7e400000, 0x400000),
        ("lqlog", 0x7e800000, 0x100000),
    ]
    for name, phys, sz in chunks:
        rem = f"/dev/{name}_{tag}.bin"
        run_cmd([ADB, "-s", s, "shell", f"/sbin/lqblk memread 0x{phys:x} {rem} 0x{sz:x}"], timeout=40)
        run_cmd([ADB, "-s", s, "pull", rem, str(OUT_DIR / f"{tag}_{name}.bin")], timeout=60)
    # Also pull p12 raw kmsg dump tail header+body (first 2 MiB of the reserved tail area has header+data)
    run_cmd([ADB, "-s", s, "shell", "/sbin/lqblk pread /dev/block/mmcblk0p12 /dev/p12log.bin 0xBFE00000 0x200000"], timeout=60)
    run_cmd([ADB, "-s", s, "pull", "/dev/p12log.bin", str(OUT_DIR / f"{tag}_p12log.bin")], timeout=60)
    print("[RESCUE] logs pulled.", flush=True)
    return True


def parse_trace(path):
    import struct
    data = Path(path).read_bytes()
    # usb_tr starts at 0x7e280000, TRACE_PHYS is also 0x7e280000
    lines = []
    for off in range(0x100, min(len(data), 0x100 + 256 * 8), 8):
        st, val = struct.unpack_from("<II", data, off)
        if st == 0 and val == 0:
            continue
        lines.append(f"trace[{st:#x}] = {val:#x} ({val})")
    return "\n".join(lines)


def parse_lqr(path):
    data = Path(path).read_bytes()
    if data[:8] != b"LQRM0001":
        return f"(bad lqram magic {data[:16]!r})"
    total = int.from_bytes(data[8:12], "little")
    wrapped = int.from_bytes(data[12:16], "little")
    body = data[4096:]
    cap = len(body)
    raw = (body[total % cap:] + body[:total % cap]) if wrapped else body[:min(total, cap)]
    return raw.decode("utf-8", "replace")


def parse_lqr2(path):
    data = Path(path).read_bytes()
    if data[:8] != b"LQR20002":
        return ""
    pos = int.from_bytes(data[8:12], "little")
    return data[4096:4096 + min(pos, len(data) - 4096)].decode("utf-8", "replace")


def main():
    import json
    import re
    import sys
    cdc_seen = False
    serial_log_path.write_bytes(b"")
    th = threading.Thread(target=serial_worker, daemon=True)
    th.start()

    fser = ensure_liquid_fb()
    rc, prod = run_cmd([FB, "-s", fser, "getvar", "product"])
    print("[FB] verified LIQUID product", flush=True)

    t0 = time.time()
    print("[BOOT] fastboot boot v5...", flush=True)
    rc, out = run_cmd([FB, "-s", fser, "boot", V5_IMG], timeout=60)
    print(f"[BOOT] fastboot rc={rc} out={out.strip()}", flush=True)
    if rc != 0:
        stop_flag.set()
        raise RuntimeError("Candidate fastboot boot failed")

    events_log = (OUT_DIR / "v5h_boot_timeline.log").open("w", encoding="utf-8")
    last_state = ""
    last_adb = set()
    fb_first_seen = None
    adb_android = set()

    while time.time() - t0 < 190:
        el = time.time() - t0
        adbs = {s: state for s, state in adb_devices().items()
                if s in {fser, "0123456789ABCDEF"}}
        fbs = liquid_fb_devices()
        new_adb = set(adbs.keys()) - last_adb
        last_adb = set(adbs.keys())
        for s in new_adb:
            msg = f"[{el:6.2f}s] LIQUID ADB appeared ({adbs[s]})\n"
            print(msg.strip(), flush=True)
            events_log.write(msg)
            events_log.flush()
            if s != "0123456789ABCDEF":
                rc, o = run_cmd([ADB, "-s", s, "shell", "getprop ro.build.version.release; cat /sys/kernel/lqrescue/rescue_seconds"], timeout=8)
                msg2 = f"[{time.time()-t0:6.2f}s] LIQUID ADB PROBE: {o.strip()}\n"
                print(msg2.strip(), flush=True)
                events_log.write(msg2)
                events_log.flush()
                adb_android.add(s)
        coms = [d for d, _ in list_vid0525_ports()]
        cdc_seen |= bool(coms)
        state = f"fb={bool(fbs)} liquid_adb_count={len(adbs)} usb0525={coms}"
        if state != last_state:
            msg = f"[{el:6.2f}s] STATE {state}\n"
            print(msg.strip(), flush=True)
            events_log.write(msg)
            events_log.flush()
            last_state = state
        if fbs and el > 5:
            if fb_first_seen is None:
                fb_first_seen = el
                print(f"[{el:6.2f}s] Returned to fastboot!", flush=True)
            elif el > fb_first_seen + 3:
                break
        if adb_android:
            for s in list(adb_android):
                rc, o = run_cmd([ADB, "-s", s, "shell", "echo 0 > /sys/kernel/lqrescue/rescue_seconds; cat /sys/kernel/lqrescue/rescue_seconds; getprop sys.boot_completed"], timeout=8)
                print(f"[{time.time()-t0:6.2f}s] LIQUID KEEPALIVE: {o.strip()}", flush=True)
            time.sleep(10)
            if el > 90:
                break
            continue
        time.sleep(1)

    events_log.close()
    stop_flag.set()
    th.join(timeout=3)
    if not pull_persistent_logs("v5h_run1"):
        raise RuntimeError("Rescue log retrieval failed")
    tag = "v5h_run1"
    lqr_txt = parse_lqr(OUT_DIR / f"{tag}_lqr.bin")
    (OUT_DIR / f"{tag}_lqram.txt").write_text(lqr_txt, encoding="utf-8")
    lqr2_txt = parse_lqr2(OUT_DIR / f"{tag}_lqr2.bin")
    (OUT_DIR / f"{tag}_lqr2.txt").write_text(lqr2_txt, encoding="utf-8")
    tr_txt = parse_trace(OUT_DIR / f"{tag}_usb_tr.bin")
    (OUT_DIR / f"{tag}_usb_trace.txt").write_text(tr_txt, encoding="utf-8")
    print(f"=== LQR2 size={len(lqr2_txt)} LQR size={len(lqr_txt)} ===", flush=True)
    print("=== USB TRACE ===\n" + tr_txt, flush=True)
    best = lqr2_txt if len(lqr2_txt) > len(lqr_txt) else lqr_txt
    timestamps = re.findall(r"\[\s*(\d+\.\d+)\]", best)
    result = {
        "candidate": Path(V5_IMG).name,
        "kernel_log_bytes": len(best.encode("utf-8")),
        "last_kernel_timestamp_seconds": float(timestamps[-1]) if timestamps else None,
        "usb_cdc_enumerated": cdc_seen,
        "usb_capture_bytes": serial_log_path.stat().st_size,
        "root_wait_observed": "Waiting for root device" in best,
        "android_first_stage_observed": "init first stage started" in best,
        "android_second_stage_observed": "init second stage started" in best,
        "panic_observed": "Kernel panic - not syncing" in best,
        "log_capture_completed": True,
    }
    (OUT_DIR / f"{tag}_result.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("=== KERNEL LOG TAIL ===\n" + "\n".join(best.splitlines()[-28:]), flush=True)
    print("V5_TEST_CYCLE_DONE", flush=True)


if __name__ == "__main__":
    main()
