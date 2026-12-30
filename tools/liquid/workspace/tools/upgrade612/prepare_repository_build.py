#!/usr/bin/env python3
"""Configure the native repository without private command-line overrides."""
from pathlib import Path
import re
import subprocess

root = Path("/root/liquid-mainline/linux")
build = Path("/root/liquid-mainline/build-physical-03")
project = Path("/mnt/g/msm8974")
build_script = (project / "tools/upgrade612/build_v3_run.sh").read_text()
cross = re.search(r"CROSS_COMPILE=([^\s)]+)", build_script).group(1)
configuration = build / ".config"
backup = project / "out/upgrade-612-physical-03/pre-native-kernel.config"
if not backup.exists():
    backup.write_bytes(configuration.read_bytes())
subprocess.run([str(root / "scripts/config"), "--file", str(configuration),
                "--enable", "MSM8974_LIQUID_BRINGUP",
                "--set-str", "CMDLINE", "",
                "--disable", "CMDLINE_FORCE", "--disable", "CMDLINE_EXTEND",
                "--enable", "CMDLINE_FROM_BOOTLOADER",
                "--set-str", "LOCALVERSION", "-liquid-bringup"], check=True)
args = ["make", "-C", str(root), f"O={build}", "ARCH=arm", f"CROSS_COMPILE={cross}"]
with (project / "out/upgrade-612-physical-03/repository-config.log").open("w") as log:
    subprocess.run(args + ["olddefconfig", "savedefconfig"], check=True,
                   stdout=log, stderr=subprocess.STDOUT)
text = (build / "defconfig").read_text()
assert 'CONFIG_MSM8974_LIQUID_BRINGUP=y' in text
assert not any(word in text for word in ('enforcing=0', 'androidboot.', '{{SECRET_'))
(root / "arch/arm/configs/liquid_bringup_defconfig").write_text(text)
with (project / "out/upgrade-612-physical-03/repository-build.log").open("w") as log:
    subprocess.run(args + ["-j16", "zImage", "qcom/qcom-msm8974-liquid.dtb",
                           "qcom/qcom-msm8974-liquid-bringup.dtb"], check=True,
                   stdout=log, stderr=subprocess.STDOUT)
print("NATIVE_REPOSITORY_BUILD_OK")
