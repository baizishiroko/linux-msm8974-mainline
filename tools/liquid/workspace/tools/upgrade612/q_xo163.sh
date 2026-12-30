#!/bin/bash
SRC=/root/liquid-mainline/linux
STOCK=/root/msm8974-src/kernel
python3 - <<'PY'
import re
txt = open('/root/liquid-mainline/linux/drivers/clk/qcom/gcc-msm8974.c').read()
m = re.search(r'static struct clk_regmap \*gcc_msm8974_clocks\[\] = \{(.*?)\n\};', txt, re.S)
body = m.group(1)
items = []
for line in body.splitlines():
    line = line.split('//')[0].strip().rstrip(',')
    if line:
        items.append(line)
for i in range(155, 175):
    print(i, items[i])
PY
grep -n 'define.*GCC_.*XO.*CLK\|define.*XO.*CLK' $SRC/include/dt-bindings/clock/qcom,gcc-msm8974.h
echo "=== force_legacy_kthread def ==="
grep -rn -B3 -A15 'force_legacy_kthread(' $SRC/include/ $SRC/kernel/printk/ | head -40
echo "=== stock WDT_HZ and clock ==="
grep -n 'WDT_HZ\|clk\|pet' $STOCK/arch/arm/mach-msm/msm_watchdog_v2.c | head -40
echo "=== live xo clock name in stock ==="
grep -n 'cxo_a\|cxo_clk_src\|cxo_dwc3' $STOCK/arch/arm/mach-msm/clock-8974.c | head -20