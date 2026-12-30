#!/bin/bash
SRC=/root/liquid-mainline/linux
echo "=== GDSCs ==="
grep -n 'struct gdsc\|\[.*GDSC.*\]\|\.gdscr\|USB30.*GDSC\|USB_30.*GDSC' $SRC/drivers/clk/qcom/gcc-msm8974.c | head -80
echo "=== usb branches reg offsets ==="
sed -n '2215,2355p' $SRC/drivers/clk/qcom/gcc-msm8974.c
echo "=== dwc3-qcom probe 730-845 ==="
sed -n '730,845p' $SRC/drivers/usb/dwc3/dwc3-qcom.c
echo "=== dwc3-qcom qscratch map ==="
grep -n -B5 -A20 'qscratch_base\|QSCRATCH_SIZE\|platform_ioremap' $SRC/drivers/usb/dwc3/dwc3-qcom.c | head -80
echo "=== dtsi usb nodes ==="
grep -n -i -A25 'f9200000\|f92f8800\|usb30' $SRC/arch/arm/boot/dts/qcom/*.dts* | head -120