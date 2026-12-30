#!/bin/bash
SRC=/root/liquid-mainline/linux
echo "=== header tail / actual enum count ==="
sed -n '255,285p' $SRC/include/dt-bindings/clock/qcom,gcc-msm8974.h
wc -l $SRC/include/dt-bindings/clock/qcom,gcc-msm8974.h
python3 - <<'PY'
import re
txt = open('/root/liquid-mainline/linux/drivers/clk/qcom/gcc-msm8974.c').read()
start = txt.index('static struct clk_regmap *gcc_msm8974_clocks[] = {')
end = txt.index('\n};', start)
body = txt[start:end]
# find last index
idxs = [int(x) for x in re.findall(r'\[([A-Z0-9_]+)\]', body)]
hdr = {}
for l in open('/root/liquid-mainline/linux/include/dt-bindings/clock/qcom,gcc-msm8974.h'):
    m = re.match(r'#define\s+([A-Z0-9_]+)\s+(\d+)', l)
    if m: hdr[m.group(1)] = int(m.group(2))
nums = sorted([hdr[i] for i in set(idxs) if i in hdr])
print("explicit clock entries max index:", max(nums), "count unique:", len(nums))
print("clks[163] exists in table?", 'GCC_XO_CLK' in idxs)
PY
echo "=== SMD RPM clk config symbol ==="
grep -rn 'rpmcc-msm8974' $SRC/drivers/clk/ $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi | head -10
grep -n -B5 -A20 'qcom,rpmcc' $SRC/drivers/clk/qcom/clk-smd-rpm.c | head -60
grep -n 'CONFIG_CLK_SMD_RPM\|CONFIG_QCOM_CLK_RPM\|CLK_SMD' /mnt/g/msm8974/out/upgrade-612-physical-03/kernel.config $SRC/drivers/clk/qcom/Makefile $SRC/drivers/clk/qcom/Kconfig