#!/usr/bin/env python3
"""Boot 6.12 v4 via fastboot boot, capture USB CDC serial + ADB, then pull DDR logs on fallback."""
import os
import subprocess
import threading
import time
from pathlib import Path

ADB = r"D:\UotanToolbox_Windows_x64_3.5.0\Bin\platform-tools\adb.exe"
FB = r"D:\UotanToolbox_Windows_x64_3.5.0\Bin\platform-tools\fastboot.exe"
RESCUE_IMG = r"G:\msm8974\out\upgrade-612-physical-03\boot-rescue-ram.img"
V4_IMG = r"G:\msm8974\out\upgrade-612-physical-03\boot-612-v4.img"
OUT_DIR = Path(r"G:\msm8974\out\upgrade-612-physical-03")
IGNORED_SERIALS = set(filter(None, os.environ.get("LIQUID_IGNORED_SERIALS", "").split(",")))
IGNORED_COMS = {"COM34", "COM35"}

stop_flag = threading.Event()
serial_log_path = OUT_DIR / "v4_usb_serial.log"
com_ports_seen = {}


def list_com_ports():
    ports = {}
    try:
        import serial.tools.list_ports as lp
        for p in lp.comports():
            desc = (p.description or "") + " " + (p.hwid or "")
            is_usb = (p.vid is not None) or ("USB" in desc.upper()) or ("CDC" in desc.upper())
            ports[p.device] = (desc, is_usb)
    except Exception:
        import winreg
        try:
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
            i = 0
            while True:
                try:
                    _, v, _ = winreg.EnumValue(k, i)
                    ports[v] = ("reg", False)
                    i += 1
                except OSError:
                    break
        except Exception:
            pass
    return [(dev, desc, is_usb) for dev, (desc, is_usb) in ports.items()]


def serial_worker():
    opened = {}
    with serial_log_path.open("ab", buffering=0) as logf:
        while not stop_flag.is_set():
            for dev, desc, is_usb in list_com_ports():
                if not is_usb:
                    continue
                if dev in IGNORED_COMS or dev in opened:
                    continue
                if com_ports_seen.get(dev, "").startswith("__fail"):
                    continue
                com_ports_seen[dev] = desc
                try:
                    import serial
                    s = serial.Serial(dev, 115200, timeout=0.2, write_timeout=1)
                    s.dtr = True
                    opened[dev] = s
                    logf.write(f"\n=== OPENED {dev} ({desc}) at {time.time():.2f} ===\n".encode())
                    print(f"[SERIAL] opened {dev} ({desc})", flush=True)
                except Exception as e:
                    # Don't spam logf with repeated open failures; mark seen for a cooldown
                    if dev not in com_ports_seen or not com_ports_seen[dev].startswith("__fail"):
                        logf.write(f"\n=== FAILED OPEN {dev}: {e} ===\n".encode())
                        print(f"[SERIAL] open failed {dev}: {e}", flush=True)
                        com_ports_seen[dev] = "__fail__" + str(e)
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
            time.sleep(0.25)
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


def fb_devices():
    rc, out = run_cmd([FB, "devices"])
    res = []
    for line in out.splitlines():
        ps = line.split()
        if len(ps) == 2 and ps[1] == "fastboot" and ps[0] not in IGNORED_SERIALS:
            res.append(ps[0])
    return res


def rescue_adb_present():
    return "0123456789ABCDEF" in adb_devices()


def ensure_bootloader():
    if fb_devices():
        return fb_devices()[0]
    if rescue_adb_present():
        run_cmd([ADB, "-s", "0123456789ABCDEF", "reboot", "bootloader"], timeout=15)
    else:
        devs = list(adb_devices().keys())
        if devs:
            run_cmd([ADB, "-s", devs[0], "reboot", "bootloader"], timeout=15)
    t0 = time.time()
    while time.time() - t0 < 30:
        fs = fb_devices()
        if fs:
            return fs[0]
        time.sleep(1)
    raise RuntimeError("device did not enter fastboot")


def enter_rescue_and_pull(tag):
    print(f"[RESCUE] booting in-RAM rescue to read persistent logs ({tag})...", flush=True)
    fser = ensure_bootloader()
    rc, out = run_cmd([FB, "-s", fser, "boot", RESCUE_IMG], timeout=60)
    print("[RESCUE] fastboot boot rc:", rc, out.strip(), flush=True)
    t0 = time.time()
    while time.time() - t0 < 40:
        if rescue_adb_present():
            break
        time.sleep(1)
    if not rescue_adb_present():
        print("[RESCUE] rescue ADB did not appear", flush=True)
        return
    time.sleep(1)
    s = "0123456789ABCDEF"
    run_cmd([ADB, "-s", s, "shell", "/sbin/lqblk memread 0x7e100000 /dev/lqr.bin 0x200000"], timeout=30)
    run_cmd([ADB, "-s", s, "shell", "/sbin/lqblk memread 0x7e600000 /dev/lql.bin 0x100000"], timeout=30)
    run_cmd([ADB, "-s", s, "shell", "/sbin/lqblk pread /dev/block/mmcblk0p12 /dev/p12log.bin 0xBFE00000 0x400000"], timeout=60)
    run_cmd([ADB, "-s", s, "pull", "/dev/lqr.bin", str(OUT_DIR / f"{tag}_lqr.bin")], timeout=30)
    run_cmd([ADB, "-s", s, "pull", "/dev/lql.bin", str(OUT_DIR / f"{tag}_lql.bin")], timeout=30)
    run_cmd([ADB, "-s", s, "pull", "/dev/p12log.bin", str(OUT_DIR / f"{tag}_p12log.bin")], timeout=60)
    print("[RESCUE] logs pulled.", flush=True)


def parse_lqram(path):
    data = Path(path).read_bytes()
    if data[:8] != b"LQRM0001":
        return f"(bad lqram magic {data[:16]!r})"
    total = int.from_bytes(data[8:12], "little")
    wrapped = int.from_bytes(data[12:16], "little")
    body = data[4096:]
    cap = len(body)
    if wrapped:
        start = total % cap
        raw = body[start:] + body[:start]
    else:
        raw = body[:min(total, cap)]
    return raw.decode("utf-8", "replace")


def main():
    serial_log_path.write_bytes(b"")
    th = threading.Thread(target=serial_worker, daemon=True)
    th.start()

    fser = ensure_bootloader()
    rc, prod = run_cmd([FB, "-s", fser, "getvar", "product"])
    print(f"[FB] serial={fser} product={prod.strip()}", flush=True)

    t0 = time.time()
    print("[BOOT] fastboot boot v4...", flush=True)
    rc, out = run_cmd([FB, "-s", fser, "boot", V4_IMG], timeout=60)
    print(f"[BOOT] fastboot rc={rc} out={out.strip()}", flush=True)

    events_log = (OUT_DIR / "v4_boot_timeline.log").open("w", encoding="utf-8")
    last_state = ""
    last_adb = set()
    fb_first_seen = None
    adb_android = set()

    while time.time() - t0 < 90:
        el = time.time() - t0
        adbs = adb_devices()
        fbs = fb_devices()
        new_adb = set(adbs.keys()) - last_adb
        last_adb = set(adbs.keys())
        for s in new_adb:
            msg = f"[{el:6.2f}s] ADB NEW {s} ({adbs[s]})\n"
            print(msg.strip(), flush=True)
            events_log.write(msg)
            events_log.flush()
            # Probe if ADB is root shell (Android/adbd) vs rescue
            if s != "0123456789ABCDEF":
                rc, o = run_cmd([ADB, "-s", s, "shell", "id; getprop ro.build.version.release; cat /sys/kernel/lqrescue/rescue_seconds"], timeout=8)
                msg2 = f"[{time.time()-t0:6.2f}s] ADB PROBE {s}: {o.strip()}\n"
                print(msg2.strip(), flush=True)
                events_log.write(msg2)
                events_log.flush()
                if "uid=" in o:
                    adb_android.add(s)
        state = f"fb={bool(fbs)} adb={sorted(adbs.keys())} coms={list(com_ports_seen.keys())}"
        if state != last_state:
            msg = f"[{el:6.2f}s] STATE {state}\n"
            print(msg.strip(), flush=True)
            events_log.write(msg)
            events_log.flush()
            last_state = state
        # If device fell back to fastboot (aboot banner), note and continue until 75s
        if fbs and el > 5:
            if fb_first_seen is None:
                fb_first_seen = el
                print(f"[{el:6.2f}s] Returned to fastboot!", flush=True)
            elif el - t0 > 0 and (el > 65 or fb_first_seen + 20 < el):
                break
        # If Android userspace is alive and ADB root works, stop watchdog and keep observing
        if adb_android:
            for s in list(adb_android):
                rc, o = run_cmd([ADB, "-s", s, "shell", "echo 0 > /sys/kernel/lqrescue/rescue_seconds; cat /sys/kernel/lqrescue/rescue_seconds; getprop sys.boot_completed"], timeout=8)
                print(f"[{time.time()-t0:6.2f}s] KEEPALIVE {s}: {o.strip()}", flush=True)
            time.sleep(5)
            if el > 80:
                break
            continue
        time.sleep(1)

    events_log.close()
    stop_flag.set()
    th.join(timeout=3)
    # Pull persistent RAM + p12 logs
    enter_rescue_and_pull("v4_run1")
    if (OUT_DIR / "v4_run1_lqr.bin").exists():
        text = parse_lqram(OUT_DIR / "v4_run1_lqr.bin")
        (OUT_DIR / "v4_lqram.txt").write_text(text, encoding="utf-8")
        print("=== LQRAM summary (lines:", len(text.splitlines()), ") ===", flush=True)
        print("\n".join(text.splitlines()[-120:]), flush=True)
    print("V4_TEST_CYCLE_DONE", flush=True)


if __name__ == "__main__":
    main()
