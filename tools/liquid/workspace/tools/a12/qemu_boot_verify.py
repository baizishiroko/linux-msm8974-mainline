#!/usr/bin/env python3
"""Boot the candidate LIQUID 6.12 zImage and Android 12 image in QEMU to sys.boot_completed=1.

Uses the unmodified kernel zImage and candidate image (read-only). No fake properties,
no init probe replacement. DT android,fstab mirrors the LIQUID device fstab layout.
"""
import argparse
import json
from pathlib import Path
import subprocess as sp
import sys
import time


def run(cmd, check=True, **kw):
    return sp.run([str(c) for c in cmd], check=check, **kw)


def build_dtb(dtb_path: Path, sys_dev="/dev/block/vda", data_dev="/dev/block/vdb"):
    cmd = [
        "qemu-system-arm", "-no-user-config", "-nodefaults",
        "-machine", f"virt,highmem=off,gic-version=2,dumpdtb={dtb_path}",
        "-accel", "tcg", "-cpu", "cortex-a15", "-m", "2048M", "-smp", "4",
        "-nic", "none", "-audio", "none", "-display", "none", "-monitor", "none",
        "-serial", "file:/dev/null", "-no-reboot", "-S",
    ]
    p = sp.Popen(cmd, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.PIPE)
    try:
        deadline = time.time() + 20
        while time.time() < deadline and not dtb_path.exists():
            time.sleep(0.1)
        time.sleep(0.3)
    finally:
        p.terminate()
        try:
            p.wait(timeout=5)
        except Exception:
            p.kill()
    if not dtb_path.exists():
        raise RuntimeError("QEMU dumpdtb failed")

    nodes = ["/firmware", "/firmware/android", "/firmware/android/fstab",
             "/firmware/android/fstab/system", "/firmware/android/fstab/data"]
    for node in nodes:
        if sp.run(["fdtget", "-p", str(dtb_path), node], capture_output=True).returncode:
            run(["fdtput", "-c", str(dtb_path), node])

    props = {
        "/firmware/android": {"compatible": "android,firmware"},
        "/firmware/android/fstab": {"compatible": "android,fstab"},
        "/firmware/android/fstab/system": {
            "compatible": "android,system", "dev": sys_dev,
            "type": "ext4", "mnt_flags": "ro,noload",
            "fsmgr_flags": "wait,first_stage_mount",
        },
        "/firmware/android/fstab/data": {
            "compatible": "android,userdata", "dev": data_dev,
            "type": "ext4", "mnt_flags": "nosuid,nodev,noatime,errors=continue",
            "fsmgr_flags": "wait,nofail",
        },
    }
    for node, kv in props.items():
        for k, v in kv.items():
            run(["fdtput", "-t", "s", str(dtb_path), node, k, v])

    # Enable simple-framebuffer? QEMU virt with virtio-gpu uses its own node from DT; keep as is.
    return dtb_path


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--kernel", type=Path,
                    default=Path("/root/liquid-mainline/build-a12-r4/arch/arm/boot/zImage"))
    ap.add_argument("--image", type=Path,
                    default=Path("/mnt/g/msm8974/out/liquid-a12-04/system-a12-liquid.raw.img"))
    ap.add_argument("--out", type=Path,
                    default=Path("/mnt/g/msm8974/audit/liquid-a12/qemu-boot-a12-04/attempt-01"))
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--cpu", default="cortex-a15")
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    dtb = build_dtb(args.out / "qemu.dtb")
    serial_log = args.out / "serial.log"

    data_img = args.out / "userdata-qemu.img"
    if not data_img.exists():
        with open(data_img, "wb") as f:
            f.truncate(1024 * 1024 * 1024)
        run(["mkfs.ext4", "-F", "-q", "-L", "userdata", str(data_img)])

    cmdline = (
        "console=ttyAMA0,115200 root=/dev/vda rootfstype=ext4 rootwait ro rootflags=noload "
        "init=/init loglevel=8 ignore_loglevel printk.devkmsg=on panic=1 "
        "androidboot.hardware=qcom androidboot.selinux=permissive selinux=1 enforcing=0"
    )

    cmd = [
        "qemu-system-arm", "-no-user-config", "-nodefaults",
        "-machine", "virt,highmem=off,gic-version=2",
        "-accel", "tcg", "-cpu", args.cpu, "-m", "2048M", "-smp", "4",
        "-nic", "user,hostfwd=tcp::15555-:5555",
        "-audio", "none", "-display", "none", "-monitor", "none",
        "-serial", f"file:{serial_log}",
        "-no-reboot",
        "-kernel", str(args.kernel), "-append", cmdline, "-dtb", str(dtb),
        # QEMU virt assigns MMIO slots in reverse command-line order; put data first
        # so system image lands on the lowest MMIO slot and enumerates as /dev/vda.
        "-drive", f"file={data_img},if=none,format=raw,id=data",
        "-device", "virtio-blk-device,drive=data",
        "-drive", f"file={args.image},if=none,format=raw,id=sys,read-only=on",
        "-device", "virtio-blk-device,drive=sys",
        "-device", "virtio-gpu-device",
    ]
    (args.out / "cmd.json").write_text(json.dumps({"argv": cmd, "cmdline": cmdline}, indent=2))
    print("QEMU starting:", " ".join(cmd[:20]), "...", flush=True)
    t0 = time.time()
    with open(args.out / "qemu.stderr.log", "wb") as ferr:
        p = sp.Popen(cmd, stdin=sp.DEVNULL, stdout=ferr, stderr=ferr)
        (args.out / "pid").write_text(str(p.pid))
        print("QEMU pid:", p.pid, flush=True)
        last_report = 0
        boot_completed_seen = None
        panic_seen = False
        try:
            while True:
                elapsed = time.time() - t0
                text = ""
                if serial_log.exists():
                    raw = serial_log.read_bytes()
                    text = raw.decode("utf-8", "replace")
                if "Kernel panic" in text:
                    panic_seen = True
                    print("KERNEL PANIC detected!", flush=True)
                    break
                if "LQ_ANDROID_BOOT_COMPLETED=1" in text or ("sys.boot_completed" in text and "[boot_completed]: [1]" in text):
                    if boot_completed_seen is None:
                        boot_completed_seen = elapsed
                        print(f"BOOT_COMPLETED detected at {elapsed:.1f}s!", flush=True)
                        # Give getprop dump + settling 15s more
                if boot_completed_seen is not None and elapsed - boot_completed_seen > 25:
                    print("Grace window complete, stopping QEMU.", flush=True)
                    break
                if p.poll() is not None:
                    print("QEMU exited with rc:", p.returncode, flush=True)
                    break
                if elapsed - last_report >= 30:
                    last_report = elapsed
                    tail = "\n".join(text.splitlines()[-8:])
                    print(f"--- t={elapsed:.0f}s serial_size={len(text)} last lines ---\n{tail}", flush=True)
                if elapsed >= args.timeout:
                    print("TIMEOUT reached, stopping QEMU.", flush=True)
                    break
                time.sleep(5)
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=10)
                except Exception:
                    p.kill()

    text = serial_log.read_text(errors="replace") if serial_log.exists() else ""
    checks = {
        "kernel_panic": panic_seen or "Kernel panic" in text,
        "init_first_stage": "init first stage started" in text,
        "switch_root_system": "Switching root to '/system'" in text,
        "init_second_stage": "init second stage started" in text,
        "selinux_loaded": "Loaded file_contexts" in text or "SELinux: Loaded" in text,
        "apexd_activated": "Marking APEXd as activated" in text,
        "e2fsck_enoent": "e2fsck failed: No such file or directory" in text or "executing /system/bin/e2fsck failed" in text,
        "read_only_metadata_fail": "mkdir /metadata/vold" in text and "Read-only file system" in text,
        "boot_completed_marker": "LQ_ANDROID_BOOT_COMPLETED=1" in text,
        "boot_completed_prop1": ("sys.boot_completed" in text and ("[1]" in text)),
        "system_server_started": "Starting system_server" in text or "start system_server" in text,
        "surfaceflinger_restarts": text.count("starting service 'surfaceflinger'"),
        "zygote_starts": text.count("starting service 'zygote'"),
        "elapsed_s": round(time.time() - t0, 1),
    }
    (args.out / "result.json").write_text(json.dumps(checks, indent=2) + "\n")
    print(json.dumps(checks, indent=2), flush=True)


if __name__ == "__main__":
    main()
