#!/bin/bash
STOCK=/root/msm8974-src/kernel
DTS=/tmp/stock_runtime.dts
for ph in 3e 3f 40 5a 5b 4c; do
  echo "=== phandle 0x$ph ==="
  grep -n -B35 "phandle = <0x$ph>;" $DTS | grep -E '^\d+-[a-zA-Z0-9,]+@|^\d+-[a-zA-Z0-9_-]+ \{|regulator-name|clock-output-names|clk|reg = ' | tail -6
done
echo "=== QSCRATCH offsets in dwc3-msm ==="
grep -n 'QSCRATCH\|HS_PHY_CTRL\|SS_PHY_CTRL\|qscratch_base\|base =' $STOCK/drivers/usb/dwc3/dwc3-msm.c | head -50
grep -rn 'QSCRATCH_BASE\|HS_PHY_CTRL_REG\|SS_PHY_CTRL_REG\|QSCRATCH_GENERAL_CFG\|QSCRATCH_CTRL_REG' $STOCK/drivers/usb/dwc3/*.h $STOCK/drivers/usb/dwc3/dwc3-msm.c | head -30
echo "=== stock probe clocks/supplies 2890-3070 ==="
sed -n '2895,3065p' $STOCK/drivers/usb/dwc3/dwc3-msm.c
echo "=== stock usb clock init 5940-5980 ==="
sed -n '5940,5985p' $STOCK/arch/arm/mach-msm/clock-8974.c