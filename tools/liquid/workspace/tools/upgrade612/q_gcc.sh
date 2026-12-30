#!/bin/bash
SRC=/root/liquid-mainline/linux
STOCK=/root/msm8974-src/kernel
echo "=== gcc init level ==="
tail -60 $SRC/drivers/clk/qcom/gcc-msm8974.c
echo "=== clock-controller node in dtsi ==="
grep -n -A20 'clock-controller@fc400000\|gcc: clock-controller' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi
echo "=== clk_core_enable rollback ==="
grep -n -A45 '^static int clk_core_enable(' $SRC/drivers/clk/clk.c
echo "=== stock dwc3-msm vddcx and 2840-2905 ==="
sed -n '1275,1350p' $STOCK/drivers/usb/dwc3/dwc3-msm.c
sed -n '2845,2905p' $STOCK/drivers/usb/dwc3/dwc3-msm.c
echo "=== phandle 0x5b and 0x5a exact ==="
python3 - <<'PY'
import re
lines = open('/tmp/stock_runtime.dts').read().splitlines()
for ph in ['3e', '3f', '40', '5a', '5b', '4c']:
    for i, l in enumerate(lines):
        if f'phandle = <0x{ph}>;' in l:
            # find enclosing node start
            for j in range(i, max(0, i-80), -1):
                if re.match(r'^\t+[a-zA-Z0-9,_.-]+(@[0-9a-f]+)? \{', lines[j]):
                    print(f"0x{ph}: {lines[j].strip()} | " + (lines[j+2].strip() if j+2 < len(lines) else ""))
                    break
            break
PY