#!/bin/bash
SRC=/root/liquid-mainline/linux
DTB=/mnt/g/msm8974/out/upgrade-612-physical-03/liquid-612-v3.dtb
dtc -I dtb -O dts $DTB > /tmp/v4_check.dts 2>/dev/null
grep -n 'usb\|soc {' /tmp/v4_check.dts | head -40
grep -n -A40 'usb30@' /tmp/v4_check.dts | head -50
echo "=== GCC_XO_CLK index 163 in table ==="
python3 - <<'PY'
txt = open('/root/liquid-mainline/linux/drivers/clk/qcom/gcc-msm8974.c').read()
start = txt.index('static struct clk_regmap *gcc_msm8974_clocks[] = {')
end = txt.index('};', start)
body = txt[start:end]
import re
entries = re.findall(r'\[([A-Z0-9_]+)\]\s*=\s*&([a-zA-Z0-9_]+)', body)
print("max explicit idx entry sample:", entries[-5:], "count:", len(entries))
print("163 in header:", [l for l in open('/root/liquid-mainline/linux/include/dt-bindings/clock/qcom,gcc-msm8974.h') if ' 163' in l or '\t163' in l])
PY
echo "=== rpmcc / SMD RPM clock config ==="
grep -n -i 'CLK_QCOM_SMD_RPM\|RPM_SMD\|qcom,smd-rpm-clocks\|rpmcc' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi | head -20
grep -n 'CONFIG_CLK_QCOM_SMD_RPM\|CONFIG_QCOM_RPMCC\|CONFIG_QCOM_SMD_RPM' /mnt/g/msm8974/out/upgrade-612-physical-03/kernel.config /root/liquid-mainline/linux/drivers/clk/qcom/Kconfig