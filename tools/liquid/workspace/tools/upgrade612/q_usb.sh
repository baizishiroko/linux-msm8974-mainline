#!/bin/bash
SRC=/root/liquid-mainline/linux
echo "=== GCC USB30 clocks ==="
grep -n -i 'usb30\|usb_30\|usb3' $SRC/drivers/clk/qcom/gcc-msm8974.c | head -60
echo "=== DTSI usb ==="
grep -n -A45 -B3 'usb30\|usb3\|usb@f92' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi | head -120
echo "=== DTSI gdsc ==="
grep -n -A15 -B5 'USB30\|usb30' $SRC/drivers/clk/qcom/gcc-msm8974.c | grep -A10 -B5 'gdsc\|GDSC' | head -60
echo "=== dwc3-qcom ==="
grep -n 'QSCRATCH\|dwc3_msm\|power\|gdsc\|clk\|reset\|hs_phy\|utmi\|dpdm' $SRC/drivers/usb/dwc3/dwc3-qcom.c | head -100