#!/usr/bin/env python3
"""Package a native LIQUID 6.12 build into a legacy boot image."""
import argparse
import gzip
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess as sp
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mainline.check_carveouts import inspect
from pack_boot import pack_image, parse_image


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("out", type=Path, help="directory containing miniram.gz and qcdt.img")
    parser.add_argument("tag")
    parser.add_argument("--rescue-seconds", type=int, default=600,
                        help="warm reset delay for a temporary trial, 0 for persistent boot")
    parser.add_argument("--maxcpus", type=int, default=1,
                        choices=(1, 2, 3, 4), help="maximum online CPUs")
    usb = parser.add_mutually_exclusive_group()
    usb.add_argument("--serial-console", action="store_true",
                     help="debug trial: keep the LIQUID serial gadget and ttyGS0 console")
    usb.add_argument("--adb-acm", action="store_true",
                     help="bind FunctionFS pure ADB on the UDC (no serial gadget)")
    parser.add_argument("--mesa-trial", action="store_true",
                        help="activate LIQUID Mesa sidecars for this boot only")
    parser.add_argument("--adreno-trial", action="store_true",
                        help="opt into experimental LIQUID A330 and SMMU probing")
    parser.add_argument("--fb-divisor", type=int, choices=(1, 2, 3), default=1,
                        help="scale fbdev with MDP5 on the 1080p LIQUID panel")
    parser.add_argument("--r28-baseline", action="store_true",
                        help="reproduce the 640x360 Mesa trial with 64 MiB and no VT blanking")
    parser.add_argument("--daily-boot", action="store_true",
                        help="build a flashed boot partition image without rescue resets")
    parser.add_argument("--ramdisk", type=Path,
                        help="override initramfs path (must be a gzipped cpio with TRAILER!!!)")
    args = parser.parse_args()
    if args.daily_boot:
        args.adb_acm = not args.serial_console
        args.maxcpus = 4
        args.adreno_trial = True
        args.mesa_trial = True
        # Daily ADB uses native 1920x1080 fbdev (divisor 1) with 160 MiB VRAM;
        # only opt into scaled fbdev when --r28-baseline is explicitly given.
        if args.r28_baseline:
            args.fb_divisor = 3
        if not args.serial_console:
            args.rescue_seconds = 0
        elif args.rescue_seconds <= 0:
            args.rescue_seconds = 600
    elif args.serial_console:
        # Temporary serial debug trial: verified r28 desktop config + rescue timeout.
        args.maxcpus = 4
        args.adreno_trial = True
        args.mesa_trial = True
        args.fb_divisor = 3
        args.r28_baseline = True
        if args.rescue_seconds <= 0:
            args.rescue_seconds = 600
    if args.r28_baseline and not args.daily_boot:
        require(args.mesa_trial and args.fb_divisor == 3 and args.rescue_seconds > 0,
                "r28 baseline requires a temporary 640x360 Mesa trial")
    require(0 <= args.rescue_seconds <= 600, "invalid rescue timeout")
    if not args.daily_boot and not args.adb_acm:
        args.serial_console = True
    require(re.fullmatch(r"[a-z0-9_-]{1,24}", args.tag) is not None, "invalid tag")
    boot = args.build / "arch/arm/boot"
    config = (args.build / ".config").read_text().splitlines()
    for flag in (
        "CONFIG_MSM8974_LIQUID_BRINGUP=y",
        "CONFIG_ARM_APPENDED_DTB=y",
        "# CONFIG_ARM_ATAG_DTB_COMPAT is not set",
        'CONFIG_CMDLINE=""',
        "CONFIG_U_SERIAL_CONSOLE=y",
        "CONFIG_USB_G_SERIAL=y",
    ):
        require(flag in config, f"missing {flag}")
    release = (args.build / "include/config/kernel.release").read_text().strip()
    require(release.startswith("6.12."), "unexpected kernel release")
    ramdisk = args.ramdisk if args.ramdisk else args.out / "miniram.gz"
    qcdt = args.out / "qcdt.img"
    require(b"TRAILER!!!" in gzip.decompress(ramdisk.read_bytes()), "invalid ramdisk cpio")
    require(qcdt.read_bytes().startswith(b"QCDT"), "invalid QCDT")

    serial = "androidboot.liquid_serial=1 " if args.serial_console else ""
    if args.adb_acm:
        for flag in ("CONFIG_USB_CONFIGFS_ACM=y", "CONFIG_USB_CONFIGFS_F_FS=y"):
            require(flag in config, f"missing {flag}")
        # Pure ADB daily: no serial gadget, no ttyGS0 console.
        serial = "g_serial.enable=0 "
    display = ""
    if "CONFIG_DRM_MSM_MDP5=y" in config:
        # Double buffering triggers RenderEngine faults with A12's default
        # gralloc. Use the single-buffer copy path without a VT cursor.
        # Non-scanout GEM buffers now live in shmem; only scanout/framebuffer
        # objects use VRAM (allocated from the CMA pool). Keep 64m VRAM and
        # 256m CMA as verified on device, and disable VT console blanking.
        vram = 64
        display = f"msm.vram={vram}m cma=256m vt.global_cursor_default=0 consoleblank=0 "
    if args.adreno_trial:
        require(display and "CONFIG_ARM_SMMU=y" in config, "A330 requires MDP5 and SMMU")
        display += "firmware_class.path=/vendor/firmware "
    if args.fb_divisor != 1:
        require(display and "CONFIG_DRM_FBDEV_OVERALLOC=100" in config,
                "scaled fbdev requires single-buffer MDP5")
        display += f"msm.liquid_fb_div={args.fb_divisor} "
    verbose = "ignore_loglevel " if args.fb_divisor == 1 else ""
    cpu_idle = "cpuidle.off=1 "
    if args.mesa_trial:
        require(args.adreno_trial and "CONFIG_CPU_IDLE=y" not in config,
                "Mesa requires Adreno and the bringup kernel without CPU idle")
        cpu_idle = "androidboot.lqgpu=1 "
    panic_arg = "panic=0 "
    is_persistent = args.daily_boot and not args.serial_console
    rescue_arg = (
        "liquid_rescue.persistent=1 liquid_rescue.rescue_seconds=0 "
        if is_persistent else
        f"liquid_rescue.rescue_seconds={args.rescue_seconds} liquid_rescue.rescue_usb_poke=1 "
    )
    # Daily ADB boot must NOT use ttyGS0 as printk console (gs_console UAF on UDC
    # reconfiguration). Serial trials keep console=ttyGS0.
    con_arg = "console=lqram " if args.adb_acm else "console=lqram console=ttyGS0 "
    cmdline = (
        f"{serial}{display}"
        f"{con_arg}root=/dev/mmcblk0p12 rootfstype=ext4 "
        f"rootwait ro rootflags=noload init=/init maxcpus={args.maxcpus} {cpu_idle}"
        f"clk_ignore_unused regulator_ignore_unused {panic_arg}"
        f"{verbose}androidboot.hardware=qcom androidboot.selinux=permissive "
        "enforcing=0 printk.devkmsg=on " + rescue_arg + f"liquid.build={args.tag}"
    )
    require(len(cmdline.encode("ascii")) < 512, "boot command line too long")

    dest = args.out / args.tag
    dest.mkdir(parents=True, exist_ok=False)
    dtb = dest / "liquid-bringup.dtb"
    shutil.copyfile(boot / "dts/qcom/qcom-msm8974-liquid-bringup.dtb", dtb)
    start, tags, kernel_addr = 0x02000000, 0x01E00000, 0x8000
    end = start + ramdisk.stat().st_size
    for key, kind, value in (
        ("bootargs", "s", cmdline),
        ("linux,initrd-start", "x", f"{start:x}"),
        ("linux,initrd-end", "x", f"{end:x}"),
    ):
        sp.run(["fdtput", "-t", kind, str(dtb), "/chosen", key, value], check=True)
        got = sp.check_output(["fdtget", "-t", kind, str(dtb), "/chosen", key], text=True).strip()
        require(got == value, f"chosen {key} mismatch: {got!r}")
    if args.adreno_trial:
        for node in ("/soc/iommu@fdb10000", "/soc/gpu@fdb00000"):
            sp.run(["fdtput", "-t", "s", str(dtb), node, "status", "okay"], check=True)
    carveouts = inspect(dtb)
    require(carveouts["coverage_passed"], "firmware carveout check failed")
    (dest / "carveouts.json").write_text(json.dumps(carveouts, indent=2) + "\n", encoding="utf-8")
    for name, base, size in (
        ("lqram_log", "7e100000", "100000"),
        ("lqusb_trace", "7e280000", "1000"),
        ("lqr2_log", "7e400000", "400000"),
        ("lqrescue_log", "7e800000", "200000"),
    ):
        node = f"/reserved-memory/{name}@{base}"
        reg = sp.check_output(["fdtget", "-t", "x", str(dtb), node, "reg"], text=True).split()
        require(reg == [base, size], f"unexpected reservation {node}: {reg}")

    zimage = (boot / "zImage").read_bytes()
    dtb_bytes = dtb.read_bytes()
    require(struct.unpack(">I", dtb_bytes[:4])[0] == 0xD00DFEED, "bad DTB magic")
    appended = zimage + dtb_bytes
    appended_path = dest / "zImage-dtb"
    appended_path.write_bytes(appended)
    image_size = (boot / "Image").stat().st_size
    require(kernel_addr + max(image_size, len(appended)) <= tags, "kernel overlaps tags/QCDT")
    require(tags + qcdt.stat().st_size <= start and end <= 0x05D00000, "ramdisk exceeds RAM window")

    image = dest / "boot.img"
    # Never place a QCDT blob in the legacy dt field of the boot header:
    # LIQUID aboot then validates/selects from that QCDT instead of copying the
    # appended bring-up DTB to tags_addr (which only fastboot boot falls back to).
    empty_dt = dest / "empty-dt.bin"
    empty_dt.write_bytes(b"")
    pack_image(
        kernel_path=appended_path,
        ramdisk_path=ramdisk,
        dt_path=empty_dt,
        output_path=image,
        cmdline=cmdline,
        kernel_addr=kernel_addr,
        ramdisk_addr=start,
        tags_addr=tags,
        page_size=2048,
        board_name="liquid-msm8974",
    )
    header, parts = parse_image(image)
    require(image.stat().st_size <= 16 << 20, "boot image exceeds 16 MiB partition")
    require(header["id_matches_payload"], "boot image id mismatch")
    require(header["cmdline"] == cmdline, "boot header cmdline mismatch")
    require(parts[:4] == (appended, ramdisk.read_bytes(), b"", b"") and header["dt_size"] == 0,
            "payload mismatch (dt_size must be 0 to use appended DTB)")
    meta = {
        "tag": args.tag,
        "release": release,
        "image_bytes": image.stat().st_size,
        "kernel_dtb_bytes": len(appended),
        "initrd_end": hex(end),
        "dtb_carveouts_ok": carveouts["coverage_passed"],
        "cmdline": cmdline,
    }
    (dest / "build.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
