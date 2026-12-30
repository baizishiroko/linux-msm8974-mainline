#!/usr/bin/env bash
S=/root/liquid-mainline/linux
K=/root/msm8974-hh11/msm8974/work/kernel-8974
echo "=== 6.12 boards with dwc3 / usb30 ==="
grep -rln "usb30\|f9200000\|snps,dwc3" "$S/arch/arm/boot/dts/qcom/" | head -20
grep -n -B 5 -A 40 "usb30" "$S/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi"
echo "=== 6.12 sdhc_1 and gcc and reserved-memory ==="
grep -n -A 18 "gcc: clock-controller\|reserved_memory:" "$S/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi" | head -80
sed -n '490,535p' "$S/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi"
echo "=== pm8941 supplies ==="
grep -n -E "regulators-1|supply|s3 \{|l20 \{|l6 \{|l24 \{" -A 4 "$S/arch/arm/boot/dts/qcom/pm8941.dtsi" | head -80
echo "=== decompiled sdhci ==="
grep -n -A 60 "sdhci@f9824900" /mnt/g/msm8974/device/qcom/msm8974-liquid/dts/decompiled-liquid-v2.dts | head -80
echo "=== 3.4 liquid sdcc / usb / memory configs ==="
grep -n -E "vreg_l20|l20|sdcc1|vmmc|vdd_io|pm8941_l20" "$K/arch/arm/mach-msm/board-8974.c" 2>/dev/null | head -30
