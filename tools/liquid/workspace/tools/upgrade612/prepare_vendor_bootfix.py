#!/usr/bin/env python3
"""Fix the verified A12 vendor boot files for LIQUID's mainline platform paths."""
from pathlib import Path
import sys


def patch_tree(root: Path) -> list[str]:
    fstab = root / "vendor/etc/fstab.qcom"
    hardware = root / "vendor/etc/init/hw/init.qcom.rc"
    duplicate = root / "vendor/etc/init/init.qcom.rc"
    hardware_text = hardware.read_text()
    duplicate_text = duplicate.read_text()
    marker = "# LIQUID: actions are loaded from /vendor/etc/init/hw/init.qcom.rc.\n"
    if duplicate_text != hardware_text and duplicate_text != marker:
        raise ValueError("Top-level init.qcom.rc contains independent actions; inspect it first")
    updates = {
        fstab: fstab.read_text().replace(
            "/dev/block/platform/msm_sdcc.1/by-name/",
            "/dev/block/platform/soc/f9824900.mmc/by-name/"),
        hardware: hardware_text.replace(
            "/queue/scheduler noop", "/queue/scheduler mq-deadline").replace(
            "/comp_algorithm lz4", "/comp_algorithm lzo-rle"),
        duplicate: marker,
    }
    if "service liquid_usb_logcat " not in updates[hardware]:
        updates[hardware] += (
            "\n# Forward real Android log buffers to the LIQUID USB console.\n"
            "service liquid_usb_logcat /system/bin/logcat -b all -v threadtime -f /dev/ttyGS0\n"
            "    class core\n"
            "    user root\n"
            "    group root system log\n"
            "    seclabel u:r:logcat:s0\n"
            "\non property:sys.boot_completed=1\n"
            "    write /dev/kmsg LQ_ANDROID_BOOT_COMPLETED=1\n"
        )
    changed = []
    for path, text in updates.items():
        if path.read_text() != text:
            path.write_text(text, newline="\n")
            changed.append(path.relative_to(root).as_posix())
    return changed


if __name__ == "__main__":
    for name in patch_tree(Path(sys.argv[1])):
        print("UPDATED", name)
