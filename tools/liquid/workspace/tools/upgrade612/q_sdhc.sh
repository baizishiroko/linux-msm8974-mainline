#!/bin/bash
SRC=/root/liquid-mainline/linux
grep -n -B3 -A8 'pm8941_s3' $SRC/arch/arm/boot/dts/qcom/*.dts* | head -30
grep -n -A35 'sdcc1\|sdhc_1\|sdcc@f9824900\|mmc@f9824900\|f9824900' /tmp/stock_runtime.dts | head -60
grep -n -B2 -A30 'sdhc_1' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi | head -50
grep -n 'regulators-0\|rpm_requests' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi | head -10