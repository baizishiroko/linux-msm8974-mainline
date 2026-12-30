#!/usr/bin/env python3
"""Safe device helper: only touches the msm8974 LIQUID, never other USB devices."""
import re
import subprocess
import sys
import time

ADB = r"D:\UotanToolbox_Windows_x64_3.5.0\Bin\platform-tools\adb.exe"
FB = r"D:\UotanToolbox_Windows_x64_3.5.0\Bin\platform-tools\fastboot.exe"


def run(cmd, timeout=60, check=True):
    p = subprocess.run([str(c) for c in cmd], capture_output=True, timeout=timeout)
    out = (p.stdout + p.stderr).decode("utf-8", "replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"cmd failed rc={p.returncode}: {cmd}\n{out}")
    return p.returncode, out


def adb_serial():
    _, out = run([ADB, "devices", "-l"])
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device" and "product:msm8974" in line:
            return parts[0]
    return None


def fb_serial(timeout_s=0):
    end = time.time() + timeout_s
    while True:
        _, out = run([FB, "devices"], check=False)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "fastboot":
                return parts[0]
        if time.time() >= end:
            return None
        time.sleep(1)


def adb(args, timeout=60, check=True):
    ser = adb_serial()
    if not ser:
        raise RuntimeError("LIQUID adb not online")
    return run([ADB, "-s", ser] + list(args), timeout=timeout, check=check)


def fb(args, timeout=120, check=True, serial=None):
    ser = serial or fb_serial()
    if not ser:
        raise RuntimeError("fastboot device not online")
    return run([FB, "-s", ser] + list(args), timeout=timeout, check=check)


def push_root_script(local_text, name="lq_run.sh"):
    """Run a shell script as root on stock 4.3 without nested-quote su hangs."""
    import tempfile
    from pathlib import Path
    body = local_text.replace("\r\n", "\n")
    if not body.endswith("\n"):
        body += "\n"
    body += "\nexit 0\n"
    with tempfile.NamedTemporaryFile("w", suffix=".sh", newline="\n", delete=False,
                                     encoding="utf-8") as f:
        f.write(body)
        tmp = Path(f.name)
    try:
        remote = f"/data/local/tmp/{name}"
        adb(["push", str(tmp), remote], timeout=30)
        adb(["shell", "chmod 0755 " + remote], timeout=15)
        return adb(["shell", "su 0 sh " + remote], timeout=120, check=False)
    finally:
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    print("adb_serial present:", bool(adb_serial()), "fb_serial:", bool(fb_serial()))
