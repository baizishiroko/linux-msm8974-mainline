#!/usr/bin/env python3
"""Run an Android 12 image under QEMU and summarize boot evidence."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path


DEFAULT_DTB = Path("/root/out/qemu-boot-a12-11/attempt-01/qemu.dtb")
CMDLINE = (
    "console=ttyAMA0,115200 root=/dev/vda rootfstype=ext4 rootwait ro "
    "rootflags=noload init=/init loglevel=8 ignore_loglevel printk.devkmsg=on "
    "panic=1 androidboot.hardware=qcom androidboot.selinux=permissive "
    "selinux=1 enforcing=0"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--system", required=True, type=Path)
    parser.add_argument("--kernel", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--dtb-source", type=Path, default=DEFAULT_DTB)
    parser.add_argument(
        "--userdata-seed",
        type=Path,
        help="Optional cleanable userdata image to copy for incremental first-boot testing.",
    )
    parser.add_argument("--timeout", type=int, default=420)
    parser.add_argument("--post-success", type=int, default=15)
    return parser.parse_args()


def prepare_run(args: argparse.Namespace) -> tuple[Path, Path, Path, Path]:
    attempt = args.out / "attempt-01"
    attempt.mkdir(parents=True, exist_ok=False)
    dtb = attempt / "qemu.dtb"
    shutil.copy2(args.dtb_source, dtb)

    userdata = attempt / "userdata-qemu.img"
    if args.userdata_seed is not None:
        seed = args.userdata_seed.resolve()
        if not seed.is_file():
            raise FileNotFoundError(seed)
        subprocess.run(
            ["cp", "--sparse=always", str(seed), str(userdata)],
            check=True,
        )
        subprocess.run(
            ["e2fsck", "-fy", str(userdata)],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        with userdata.open("wb") as image:
            image.truncate(1024**3)
        subprocess.run(
            ["mkfs.ext4", "-q", "-F", "-L", "userdata", str(userdata)],
            check=True,
        )

    serial = attempt / "serial.log"
    serial.touch()
    return attempt, dtb, userdata, serial


def make_command(
    args: argparse.Namespace,
    attempt: Path,
    dtb: Path,
    userdata: Path,
    serial: Path,
) -> list[str]:
    return [
        "qemu-system-arm",
        "-no-user-config",
        "-nodefaults",
        "-machine",
        "virt,highmem=off,gic-version=2",
        # The GPU driver requires the modern virtio-mmio transport.
        "-global",
        "virtio-mmio.force-legacy=false",
        "-accel",
        "tcg",
        "-cpu",
        "cortex-a15",
        "-m",
        "2048M",
        "-smp",
        "4",
        "-nic",
        "none",
        "-audio",
        "none",
        "-display",
        "none",
        "-monitor",
        "none",
        "-serial",
        f"file:{serial}",
        "-no-reboot",
        "-kernel",
        str(args.kernel),
        "-append",
        CMDLINE,
        "-dtb",
        str(dtb),
        "-drive",
        f"file={userdata},if=none,format=raw,id=data",
        "-device",
        "virtio-blk-device,drive=data",
        "-drive",
        f"file={args.system},if=none,format=raw,id=sys,read-only=on",
        "-device",
        "virtio-blk-device,drive=sys",
        "-device",
        "virtio-gpu-device",
        "-device",
        "virtio-keyboard-device",
        "-device",
        "virtio-tablet-device",
    ]


def summarize(serial: Path, elapsed: float) -> dict[str, object]:
    text = serial.read_text(errors="replace")
    lower = text.lower()
    fatal_lines = [
        line for line in text.splitlines()
        if "Fatal signal" in line
    ]
    selinux_failures = (
        "Unable to open SELinux policy",
        "Failed to load SELinux policy",
        "SELinux policy load failed",
        "Unable to load SELinux policy",
    )
    selinux_loaded = (
        bool(re.search(r"SELinux:\s+policy capability \w+=", text))
        and "Loaded file_contexts" in text
        and not any(marker in text for marker in selinux_failures)
    )
    apexd_activated = (
        (
            "Marking APEXd as activated" in text
            or "apexd: activated" in text
            or "APEX activation completed" in text
            or 'start_waiting_for_property("apexd.status", "activated"): already set' in text
        )
        and "apexd: Marking APEXd as failed" not in text
        and "APEX activation failed" not in text
    )
    system_server_started = (
        "Entered the Android system server!" in text
        or "[sys.system_server.start_count]:" in text
    )
    start_count_matches = re.findall(
        r"\[sys\.system_server\.start_count\]: \[(\d+)\]", text
    )
    if start_count_matches:
        system_server_starts = int(start_count_matches[-1])
    else:
        system_server_starts = text.count("Entered the Android system server!")
    system_server_aborts = sum(
        "(system_server)" in line for line in fatal_lines
    ) + text.count("Process: system_server")
    watchdog_kills = len(re.findall(
        r"Watchdog:.*WATCHDOG KILLING SYSTEM PROCESS", text, re.I
    ))
    return {
        "vintf_error": ("vendor interface is incompatible" in lower
                        or "build fingerprint is not consistent" in lower
                        or "vintfobject.verifywithoutavb() returns 1" in lower),
        "kernel_panic": "kernel panic" in lower,
        "ashmem_initialized": "ashmem: initialized" in text,
        "ashmem_errors": text.count("couldn't create ashmem"),
        "zygote_not_allowlisted": text.count("Not allowlisted"),
        "init_first_stage": "init first stage started" in text,
        "switch_root_system": "Switching root to '/system'" in text,
        "init_second_stage": "init second stage started" in text,
        "selinux_loaded": selinux_loaded,
        "selinux_permissive": "Permissive SELinux boot" in text,
        "apexd_activated": apexd_activated,
        "apexd_ready": "Marking APEXd as ready" in text,
        "boot_completed_marker": "LQ_ANDROID_BOOT_COMPLETED=1" in text,
        "boot_completed_prop1": "[sys.boot_completed]: [1]" in text,
        "system_server_started": system_server_started,
        "system_server_starts": system_server_starts,
        "surfaceflinger_starts": text.count("starting service 'surfaceflinger'"),
        "zygote_starts": text.count("starting service 'zygote'"),
        "audioserver_crashes": text.count("AudioFlinger::AudioFlinger"),
        "system_server_aborts": system_server_aborts,
        "all_sigabrt_count": sum("SIGABRT" in line for line in fatal_lines),
        "watchdog_waited_half": text.count("Watchdog: WAITED_HALF"),
        "watchdog_kills": watchdog_kills,
        "watchdog_abort_dumps": text.count("Aborting stack trace dump"),
        "input_dir_errors": text.count("Could not register INotify for /dev/input"),
        "audio_fmq_errors": text.count('library "libfmq.so" not found'),
        "audio_hal_link_errors": text.count(
            "Could not load /vendor/lib/hw/android.hardware.audio"
        ),
        "libstdc_missing_errors": text.count('library "libstdc++.so" not found'),
        "elapsed_s": round(elapsed, 1),
    }


def main() -> int:
    args = parse_args()
    args.system = args.system.resolve()
    args.kernel = args.kernel.resolve()
    args.out = args.out.resolve()
    for path in (args.system, args.kernel, args.dtb_source):
        if not path.is_file():
            raise FileNotFoundError(path)

    attempt, dtb, userdata, serial = prepare_run(args)
    command = make_command(args, attempt, dtb, userdata, serial)
    (attempt / "cmd.json").write_text(
        json.dumps(
            {
                "argv": command,
                "cmdline": CMDLINE,
                "userdata_seed": (
                    str(args.userdata_seed.resolve())
                    if args.userdata_seed is not None
                    else None
                ),
            },
            indent=2,
        )
        + "\n"
    )

    started = time.monotonic()
    stderr = (attempt / "qemu.stderr.log").open("wb")
    proc = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=stderr,
        start_new_session=True,
    )
    (attempt / "pid").write_text(f"{proc.pid}\n")

    success_at: float | None = None
    next_report = 30.0
    qemu_exited_early = False
    try:
        while proc.poll() is None:
            elapsed = time.monotonic() - started
            text = serial.read_text(errors="replace")
            if elapsed >= next_report:
                print(
                    f"qemu elapsed={elapsed:.0f}s "
                    f"ashmem_init={'ashmem: initialized' in text} "
                    f"system_server={'SystemServer' in text} "
                    f"boot_completed={'LQ_ANDROID_BOOT_COMPLETED=1' in text}",
                    flush=True,
                )
                next_report += 30.0
            if "LQ_ANDROID_BOOT_COMPLETED=1" in text and success_at is None:
                success_at = elapsed
                print(f"qemu boot_completed at {elapsed:.1f}s", flush=True)
            if success_at is not None and elapsed - success_at >= args.post_success:
                break
            if elapsed >= args.timeout:
                break
            time.sleep(2)
        qemu_exited_early = proc.poll() is not None
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=10)
        stderr.close()

    elapsed = time.monotonic() - started
    result = summarize(serial, elapsed)
    result["qemu_rc"] = proc.returncode
    result["qemu_exited_early"] = qemu_exited_early
    result["passed"] = bool(
        result["boot_completed_marker"]
        and result["boot_completed_prop1"]
        and result["system_server_started"]
        and result["system_server_starts"] == 1
        and result["system_server_aborts"] == 0
        and result["surfaceflinger_starts"] == 1
        and result["zygote_starts"] == 1
        and result["selinux_loaded"]
        and result["apexd_activated"]
        and result["ashmem_initialized"]
        and result["ashmem_errors"] == 0
        and result["zygote_not_allowlisted"] == 0
        and result["watchdog_kills"] == 0
        and result["input_dir_errors"] == 0
        and result["audio_fmq_errors"] == 0
        and result["audio_hal_link_errors"] == 0
        and result["libstdc_missing_errors"] == 0
        and not result["kernel_panic"]
        and not result["vintf_error"]
        and not result["qemu_exited_early"]
        and result["qemu_rc"] in (0, -signal.SIGTERM)
    )
    (attempt / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
