#!/bin/bash
SRC=/root/msm8974-src/kernel
sed -n '95,112p' $SRC/arch/arm/boot/dts/msm-gdsc.dtsi
sed -n '105,145p' $SRC/arch/arm/boot/dts/msm8974pro-pma8084-mtp.dtsi
echo "=== stock liquid dt ==="
ls /mnt/g/msm8974/audit/liquid-stock-dt-20261229-225745/ 2>/dev/null | head -20
find /mnt/g/msm8974/audit -maxdepth 3 -name '*usb*' -o -name '*ssusb*' -o -name '*dt*' 2>/dev/null | head -30
echo "=== dwc3-msm.c ==="
grep -n 'dwc3_msm_probe\|qscratch\|gdsc\|vreg\|supply\|phy\|reset\|clk\|core_clk\|mock_utmi\|hs_phy\|ss_phy' $SRC/drivers/usb/dwc3/dwc3-msm.c | head -120