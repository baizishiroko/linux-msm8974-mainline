#!/usr/bin/env python3
"""Generate a storage-isolated LIQUID DTS in the independent 6.12 checkout."""
import hashlib
import json
from pathlib import Path
import subprocess

SRC = Path('/root/liquid-mainline/linux')
DTS = SRC / 'arch/arm/boot/dts/qcom'
BOARD = DTS / 'qcom-msm8974-liquid.dts'
PIN = '432e2be01cde748af2e0b1c2288964655cfae005'
PREVIOUS = '900ebab5e89a65708d9508efd94846d157377a8d863e377e554a6c8439575516'


def git(*args):
    return subprocess.check_output(['git', '-C', SRC, *args], text=True)


if git('rev-parse', 'HEAD').strip() != PIN:
    raise SystemExit('source commit changed')
# Keep the reference power graph for review, not as verified LIQUID wiring.
# Both fixed supply providers belong inside /; the RPM overrides belong outside.
common = git('show', 'HEAD:arch/arm/boot/dts/qcom/qcom-msm8974-lge-nexus5-hammerhead.dts')
fixed = common[common.index('\tvreg_boost:'):common.index('\tvreg_wlan:')]
rpm = common[common.index('&rpm_requests {'):common.index('&sdhc_1 {')]
if fixed.count('compatible = "regulator-fixed";') != 2 or rpm.count('regulators-') != 2:
    raise SystemExit('unexpected PMIC reference structure')
fixed = fixed.replace('compatible = "regulator-fixed";', 'compatible = "regulator-fixed";\n\t\tstatus = "disabled";')
for index in (0, 1):
    node = f'regulators-{index} {{'
    rpm = rpm.replace(node, node + '\n\t\tstatus = "disabled";')
text = '''// SPDX-License-Identifier: GPL-2.0
#include "qcom-msm8974.dtsi"
#include "pm8841.dtsi"
#include "pm8941.dtsi"

/ {
	model = "Qualcomm MSM8974 LIQUID (storage-isolated port)";
	compatible = "qcom,msm8974-liquid", "qcom,msm8974";
	chassis-type = "tablet";

	aliases { serial0 = &blsp1_uart2; };
	chosen { stdout-path = "serial0:115200n8"; };

	/* Disabled hammerhead reference only. Do not drive unverified PMIC GPIOs. */
''' + fixed.rstrip() + '''
};

/* Stock boot QCDT #10: qcom,memblock-remove = <0x05d00000 0x0a200000>.
 * The SoC dtsi already covers [0x08000000,0x0ff00000). Protect the
 * missing PIL and QSEE ranges without binding a consumer or guessing RAM.
 */
&reserved_memory {
	memory@5d00000 {
		reg = <0x05d00000 0x01e00000>;
		no-map;
	};

	memory@7b00000 {
		reg = <0x07b00000 0x00500000>;
		no-map;
	};
};

/* Downstream LIQUID serial0 is at 0xf991e000. Memory needs bootloader fixup. */
&blsp1_uart2 { status = "okay"; };

/* No verified eDP driver or touchscreen supply/reset mapping yet. */
&mdss { status = "disabled"; };
&blsp1_i2c2 { status = "disabled"; };

&sdhc_1 { status = "disabled"; };
&sdhc_2 { status = "disabled"; };
&sdhc_3 { status = "disabled"; };

''' + rpm.rstrip() + '\n'
sha = hashlib.sha256(text.encode()).hexdigest()
if BOARD.is_symlink() or (BOARD.exists() and hashlib.sha256(BOARD.read_bytes()).hexdigest() not in {PREVIOUS, sha}):
    raise SystemExit('refusing to replace a locally edited board')
makefile = DTS / 'Makefile'
old = makefile.read_text()
anchor = '\tqcom-msm8974-lge-nexus5-hammerhead.dtb \\\n'
entry = '\tqcom-msm8974-liquid.dtb \\\n'
if old.count(anchor) != 1 or old.count(entry) > 1:
    raise SystemExit('unexpected qcom Makefile layout')
if not BOARD.exists() or BOARD.read_text() != text:
    BOARD.write_text(text)
if entry not in old:
    makefile.write_text(old.replace(anchor, entry + anchor))
print(json.dumps({'source_commit': PIN, 'board': str(BOARD), 'board_sha256': sha,
                  'reference_power_graph': 'disabled pending LIQUID verification',
                  'deployment_approved': False}, indent=2))
