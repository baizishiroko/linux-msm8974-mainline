#!/usr/bin/env python3
"""Validate the published source without touching a physical device."""
from pathlib import Path
import ast
import json
import os
import re
import subprocess
import sys

PROJECT = Path("/mnt/g/msm8974")
ROOT = Path("/root/liquid-mainline/linux")
BUILD = Path("/root/liquid-mainline/build-physical-03")
VERIFY = Path("/root/liquid-mainline/build-repository-config-check")
OUT = PROJECT / "out/upgrade-612-physical-03"
REPORT = {}


def run(args, logname, **kwargs):
    with (OUT / logname).open("a") as log:
        process = subprocess.run([str(a) for a in args], cwd=ROOT,
                                 stdout=log, stderr=subprocess.STDOUT, **kwargs)
    if process.returncode:
        raise RuntimeError(f"{logname}: exit {process.returncode}")


def config_values(path):
    return dict(re.findall(r"^(CONFIG_\w+)=(.*)$", path.read_text(), re.M))


def main():
    script = (PROJECT / "tools/upgrade612/build_v3_run.sh").read_text()
    cross = re.search(r"CROSS_COMPILE=([^\s)]+)", script).group(1)
    make = ["make", "-C", ROOT, "ARCH=arm", "CROSS_COMPILE=" + cross]
    run(make + ["O=" + str(VERIFY), "liquid_bringup_defconfig"],
        "repository-clean-config.log")
    config = config_values(VERIFY / ".config")
    original = config_values(BUILD / ".config")
    differences = sorted(k for k in set(config) | set(original)
                         if config.get(k) != original.get(k))
    REPORT["fresh_defconfig_differences"] = differences
    assert not differences, differences
    for symbol in ("PM_OPP", "QCOM_RPMPD", "MMC_SDHCI_MSM",
                   "USB_DWC3_QCOM", "MSM8974_LIQUID_BRINGUP"):
        assert config.get("CONFIG_" + symbol) == "y", symbol
    assert config.get("CONFIG_CMDLINE") == '""'
    assert config.get("CONFIG_CMDLINE_FORCE") is None
    assert config.get("CONFIG_CPU_FREQ") is None
    REPORT["fresh_defconfig"] = "passed"
    run(make + ["O=" + str(BUILD), "-j16", "zImage",
                "qcom/qcom-msm8974-liquid.dtb",
                "qcom/qcom-msm8974-liquid-bringup.dtb"],
        "repository-final-build.log")
    REPORT["native_zimage_and_dtbs"] = "passed"
    print("NATIVE_REBUILD_PASSED", flush=True)

    run([ROOT / "scripts/config", "--file", VERIFY / ".config",
         "--disable", "MSM8974_LIQUID_BRINGUP"], "repository-disabled-build.log")
    run(make + ["O=" + str(VERIFY), "olddefconfig"], "repository-disabled-build.log")
    run(make + ["O=" + str(VERIFY), "-j16", "drivers/usb/dwc3/dwc3-qcom.o"],
        "repository-disabled-build.log")
    assert "CONFIG_MSM8974_LIQUID_BRINGUP" not in config_values(VERIFY / ".config")
    REPORT["disabled_diagnostic_dwc3_object"] = "passed"
    print("DISABLED_DIAGNOSTIC_BUILD_PASSED", flush=True)

    snapshot = ROOT / "tools/liquid/workspace"
    sys.path.insert(0, str(snapshot / "tools/mainline"))
    from check_carveouts import inspect
    for suffix in ("liquid", "liquid-bringup"):
        path = BUILD / f"arch/arm/boot/dts/qcom/qcom-msm8974-{suffix}.dtb"
        assert inspect(path)["coverage_passed"]
    REPORT["both_firmware_carveouts"] = "passed"
    dtb = BUILD / "arch/arm/boot/dts/qcom/qcom-msm8974-liquid-bringup.dtb"
    children = subprocess.check_output(
        ["fdtget", "-l", str(dtb), "/reserved-memory"], text=True).splitlines()
    regions = set()
    for child in children:
        cells = subprocess.check_output(
            ["fdtget", "-t", "x", str(dtb), "/reserved-memory/" + child, "reg"],
            text=True).split()
        vals = [int(value, 16) for value in cells]
        regions.update(zip(vals[::2], vals[1::2]))
    assert {(0x7e100000, 0x100000), (0x7e280000, 0x1000),
            (0x7e400000, 0x400000), (0x7e800000, 0x200000)} <= regions
    REPORT["diagnostic_ram_reservations"] = "passed"
    run([sys.executable, "-B", snapshot / "tools/mainline/test_carveouts.py"],
        "repository-carveout-tests.log")
    REPORT["carveout_tests"] = 6

    syntax = {"python": 0, "bash": 0}
    for path in sorted(snapshot.rglob("*")):
        if path.suffix == ".py":
            ast.parse(path.read_text(), filename=str(path.relative_to(snapshot)))
            syntax["python"] += 1
        elif path.suffix == ".sh":
            run(["bash", "-n", path], "repository-source-syntax.log")
            syntax["bash"] += 1
    REPORT["snapshot_syntax"] = syntax
    run([cross + "gcc", "-O2", "-static", "-o",
         OUT / "repository-lqblk", snapshot / "tools/upgrade612/lqblk.c"],
        "repository-lqblk-build.log")
    REPORT["arm_lqblk_build"] = "passed"
    REPORT["hardware_test_of_native_build"] = "not run"
    print("PUBLIC_REPOSITORY_CHECKS_PASSED", flush=True)


if __name__ == "__main__":
    try:
        main()
        REPORT["result"] = "passed"
    except Exception as exc:
        REPORT["result"] = "failed"
        REPORT["failure"] = str(exc)
        raise
    finally:
        (OUT / "repository-validation.json").write_text(
            json.dumps(REPORT, indent=2) + "\n")
