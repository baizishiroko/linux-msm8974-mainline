#!/bin/bash
ls /root/msm8974-src/kernel | head -20
ls /root/msm8974-hh11/msm8974/work | head -20
for SRC in /root/msm8974-src/kernel /root/msm8974-hh11/msm8974/work/*; do
  [ -d "$SRC/drivers/usb" ] || continue
  echo "=== SRC=$SRC ==="
  ls $SRC/drivers/usb/dwc3 $SRC/drivers/usb/otg 2>/dev/null | head -40
  grep -rn -i '1e84\|1e80\|usb30.*gdsc\|usb30_gdsc' $SRC/arch/arm/mach-msm/ 2>/dev/null | head -30
  grep -rn -i 'f9200000\|f92f8800\|dwc3\|usb30' $SRC/arch/arm/boot/dts/ $SRC/arch/arm/mach-msm/board-* 2>/dev/null | grep -i -E 'liquid|8974|dtsi|dwc3|f92' | head -50
done