"""Robust LIQUID device discovery that never confuses LIQUID with adjacent ac5p or 0123456789ABCDEF."""
import subprocess
import time
from pathlib import Path

ADB = r"D:\UotanToolbox_Windows_x64_3.5.0\Bin\platform-tools\adb.exe"
FB = r"D:\UotanToolbox_Windows_x64_3.5.0\Bin\platform-tools\fastboot.exe"
TMP = Path(r"G:\msm8974\out\tmpcheck")
TMP.mkdir(parents=True, exist_ok=True)


def run(args, timeout=6):
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")
    except Exception as e:
        return -1, str(e)


def adb_transports():
    _, out = run([ADB, "devices", "-l"], timeout=6)
    items = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] in ("device", "recovery", "sideload"):
            tid = None
            for p in parts[2:]:
                if p.startswith("transport_id:"):
                    tid = p.split(":", 1)[1]
            items.append((tid or parts[0], parts[0], parts[1]))
    return items


def adb_pull(tid, remote, local):
    rc, out = run([ADB, "-t", str(tid), "pull", remote, str(local)], timeout=8)
    if rc == 0 and Path(local).exists():
        return Path(local).read_bytes()
    return None


def identify_adb(tid):
    """Strict LIQUID identification on both stock/rescue 3.4 and mainline 6.12."""
    hw = adb_pull(tid, "/sys/devices/system/soc/soc0/hw_platform", TMP / f"hw_{tid}.txt")
    hws = hw.decode("utf-8", "replace").strip() if hw else ""
    ver = adb_pull(tid, "/proc/version", TMP / f"ver_{tid}.txt")
    if not ver:
        return None
    vs = ver.decode("utf-8", "replace")
    if "6.12" in vs or "6.12" in hws:
        dt = adb_pull(tid, "/proc/device-tree/compatible", TMP / f"compat_{tid}.txt")
        dts = dt.decode("utf-8", "replace") if dt else ""
        if "qcom,msm8974-liquid" in dts or "Liquid" in hws:
            return "liquid_6.12"
        return None
    if "Liquid" not in hws:
        return None
    if "3.4" in vs or "Linux version" in vs:
        return "liquid_3.4"
    return None


def liquid_fb_serial():
    _, out = run([FB, "devices"], timeout=6)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "fastboot":
            _, prod = run([FB, "-s", parts[0], "getvar", "product"], timeout=5)
            if "msm8974" in prod.lower() or "liquid" in prod.lower():
                return parts[0]
    return None


def find_liquid(mode="any"):
    """mode: 'fb', 'adb', 'any'"""
    if mode in ("fb", "any"):
        s = liquid_fb_serial()
        if s:
            return ("fb", s)
    if mode in ("adb", "any"):
        for tid, serial, _ in adb_transports():
            kind = identify_adb(tid)
            if kind:
                return ("adb", tid, serial, kind)
    return None


if __name__ == "__main__":
    import sys
    t0 = time.time()
    last = None
    limit = float(sys.argv[1]) if len(sys.argv) > 1 else 120
    while time.time() - t0 < limit:
        f = find_liquid("any")
        key = str(f)
        if key != last:
            print(f"[{time.time()-t0:6.1f}s] LIQUID: {f}", flush=True)
            last = key
        if f:
            break
        time.sleep(1.5)
