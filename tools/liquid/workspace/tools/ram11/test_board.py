"""Temporarily boot the no-MMC test, return via the verified JB kernel, save only test flags."""
import argparse
import csv
import hashlib
import json
import re
import subprocess as sp
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "out"
SNAP = OUT / "liquid-audit-20261228-0042"
PROBE = OUT / "ram11-proof"
BASE = OUT / "boot-hh11edp-jb43-edp.img"


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def execute(*args, timeout=10):
    try:
        p = sp.run(args, capture_output=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace").strip()
    except sp.TimeoutExpired:
        return 124, ""


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def rows(p):
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def devices():
    rc, text = execute("adb", "devices", "-l")
    require(rc == 0, "adb unavailable")
    return [line.split()[0] for line in text.splitlines()
            if re.match(r"^\S+\s+device\s+", line)
            and all(word in line.split() for word in
                    ("product:msm8974", "model:msm8974", "device:msm8974"))]


def bootloaders():
    rc, text = execute("fastboot", "devices", timeout=5)
    return [s.split()[0] for s in text.splitlines() if re.match(r"^\S+\s+fastboot\b", s)] if not rc else []


def shell(unit, *args, timeout=10):
    rc, result = execute("adb", "-s", unit, "shell", *args, timeout=timeout)
    require(rc == 0, "target read failed")
    return result


def identify(unit):
    expected = {
        "getprop ro.product.device": "msm8974", "getprop ro.build.version.release": "4.3",
        "getprop ro.boot.serialno": unit, "getprop sys.boot_completed": "1",
        "cat /sys/devices/soc0/hw_platform": "Liquid", "cat /sys/devices/soc0/soc_id": "126",
        "cat /sys/devices/soc0/revision": "2.1", "cat /sys/block/mmcblk0/size": "61071360",
        "cat /sys/block/mmcblk0/mmcblk0p13/start": "7208960",
        "cat /sys/block/mmcblk0/mmcblk0p13/size": "53695437",
        "cat /sys/class/android_usb/android0/state": "CONFIGURED"}
    for query, value in expected.items():
        require(shell(unit, query) == value, "LIQUID identity or state mismatch")
    require(int(shell(unit, "cat /sys/class/power_supply/battery/capacity")) >= 60, "battery")
    p7, = [v for v in rows(SNAP / "stock-readback/verified.csv") if int(v["partition"]) == 7]
    require(sha(SNAP / "stock-readback/p07-boot.bin") == p7["sha256"].lower() and
            sha(OUT / "stock/boot.img") == p7["sha256"].lower() and
            shell(unit, "su 0 md5 /dev/block/mmcblk0p7").split()[0] == p7["device_md5"].lower(),
            "stock boot mismatch")


def boot(unit, path):
    require(unit in bootloaders(), "verified bootloader missing")
    rc, msg = execute("fastboot", "-s", unit, "boot", str(path), timeout=50)
    return rc == 0 and "FAILED" not in msg


def console_markers(text, tag):
    """Persist complete, tagged, fixed-format records only. Never dump last_kmsg."""
    require(re.fullmatch(r"[0-9A-F]{6}", tag), "invalid test tag")
    prefix = re.compile(r"^(?:<[0-7]>)?(?:\[ *[0-9]+\.[0-9]+\] *)?RAM11-" + tag + r" (.{1,100})$")
    allowed = re.compile(
        r"begin|return=bootloader|storage=unexpected|mount=failed|"
        r"binder=-?[0-9]{1,3} hw=-?[0-9]{1,3} vnd=-?[0-9]{1,3}|display=[0-9]{1,5}x[0-9]{1,5}|"
        r"(?:toybox|sh|service)=(?:timeout|[01] status=[0-9]{1,5})|"
        r"manager=(?:unavailable|fork_error|sink_error|wait_error)|manager_status=-?[0-9]{1,5}|"
        r"manager_(?:exit|signal)=[0-9]{1,3}|(?:selinuxfs|system_context_read|binder_metadata|urandom_metadata)=[01]|"
        r"(?:diagnostic|manager_diag)=[0-9A-F]{4}|manager_log=(?:unavailable|none|partial|seen)|"
        r"entropy=(?:ready|delayed|timeout|error|unsupported)|enforcing=(?:yes|no|unknown)|"
        r"(?:system_urandom|system_binder_access|system_status_access|manager_exec)=(?:ok|denied|forbidden|missing|error)|"
        r"waiting=deadline|flags=[0-9A-F]{4} usb=[01]|done=[0-9A-F]{4}")
    return [match[1] for line in text.splitlines()
            if (match := prefix.fullmatch(line)) and allowed.fullmatch(match[1])]


def main(tag, report, go):
    require(re.fullmatch("[0-9A-F]{6}", tag), "invalid test tag")
    proof = json.loads((PROBE / f"probe-{tag}.json").read_text())
    image = PROBE / f"probe-{tag}.img"
    cfg = (PROBE / "kernel.config").read_text()
    require(proof["tag"] == tag and sha(image) == proof["boot"] and
            sha(PROBE / "kernel.config") == proof["config"] and
            sha(PROBE / "zImage") == proof["kernel"] and image.stat().st_size <= 16777216 and
            not re.search(r"^CONFIG_(MMC|MMC_.+|USB_STORAGE|MSM_DLOAD_MODE)=[ym]", cfg, re.M)
            and all("CONFIG_" + k + "=y\n" in cfg for k in ("MSM_WATCHDOG_V2", "ANDROID_RAM_CONSOLE")),
            "probe preflight failed")
    hist = {v["path"]: v["sha256"].lower() for v in rows(SNAP / "image-inventory.csv")}
    require(sha(BASE) == proof["baseline"] == hist[BASE.relative_to(ROOT).as_posix()] and
            proof["source"].lower() == hist["out/system-lineage18-liquid.raw.img"] and
            proof["dt"] == sha(OUT / "jb43-edp-verify/dt.img"), "fallback or source mismatch")
    capture = (report / "before.txt").read_text().splitlines()
    require(capture == (SNAP / "pre-stage.txt").read_text().splitlines() and
            sum(l.startswith("BLOCK ") for l in capture) == 113 and
            capture[-1] == "TRIAL_OK" and "LAYOUT_OK" in capture, "snapshot does not match")
    found = devices()
    require(len(found) == 1 and not bootloaders(), "ambiguous target")
    unit = found[0]
    identify(unit)
    require(shell(unit, "su 0 ls /proc/last_kmsg") == "/proc/last_kmsg", "no persistent console")
    print("Verified unique LIQUID, stock boot, RAM image, baseline and snapshot.", flush=True)
    if not go:
        return
    start = time.monotonic()
    path = report / f"boot-{tag}.jsonl"
    path.touch(exist_ok=False)

    def event(name, **kw):
        row = dict(seconds=round(time.monotonic() - start, 1), event=name, **kw)
        with path.open("a", encoding="ascii") as f:
            f.write(json.dumps(row) + "\n")
        print(row, flush=True)

    require(execute("adb", "-s", unit, "reboot", "bootloader")[0] == 0, "reboot request failed")
    event("requested_bootloader")
    until = time.monotonic() + 55
    while time.monotonic() < until and unit not in bootloaders():
        time.sleep(1)
    require(unit in bootloaders(), "no verified fastboot target after reboot")
    event("verified_bootloader")
    rc, desc = execute("fastboot", "-s", unit, "getvar", "product")
    product_ok = not rc and re.search(r"product:\s*(?:msm8974|liquid)\b", desc, re.I)
    launched = False
    observed = None
    try:
        require(product_ok, "unexpected bootloader product")
        require(sha(image) == proof["boot"], "changed test image")
        launched = boot(unit, image)
        event("ram_download", accepted=launched)
        require(launched, "temporary download failed")
        time.sleep(4)
        until = time.monotonic() + 145
        while time.monotonic() < until:
            if unit in bootloaders():
                event("automatic_bootloader_return")
                break
            if unit in devices():
                event("automatic_stock_return")
                break
            if observed is None:
                rc, pnp = execute("pnputil", "/enum-devices", "/connected", "/bus", "USB", timeout=3)
                match = re.search(r"LQ11" + tag + r"([0-9A-F]{4})", pnp.replace("\0", ""), re.I)
                if match:
                    observed = match[1].upper()
                    event("usb_probe", flags=observed)
            time.sleep(1)
    finally:
        if unit in bootloaders():
            require(sha(BASE) == proof["baseline"], "fallback changed")
            ok = boot(unit, BASE)
            event("baseline_download", accepted=ok)
            if not ok and unit in bootloaders():
                ok = execute("fastboot", "-s", unit, "reboot")[0] == 0
                event("stock_reboot_requested", accepted=ok)
        until = time.monotonic() + 165
        restored = False
        while time.monotonic() < until:
            if unit in devices() and execute("adb", "-s", unit, "shell",
                                            "getprop sys.boot_completed")[1] == "1":
                restored = True
                break
            time.sleep(2)
        event("stock_boot_completed", ok=restored)
        if restored:
            identify(unit)
            event("stock_identity_and_boot_verified")
            prev = shell(unit, "su 0 cat /proc/last_kmsg", timeout=20)
            evidence = console_markers(prev, tag)
            for item in evidence:
                event("kernel_marker", result=item)
            event("console_summary", deadline_armed="RAM11: rescue deadline armed" in prev,
                  deadline_fired="RAM11: kernel deadline" in prev,
                  panic="Kernel panic" in prev, markers=len(evidence))
        require(restored, "stock system return not verified")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("tag")
    ap.add_argument("report", type=Path)
    ap.add_argument("--boot", action="store_true")
    opts = ap.parse_args()
    main(opts.tag, opts.report, opts.boot)
