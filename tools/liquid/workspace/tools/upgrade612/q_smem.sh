#!/bin/bash
SRC=/root/liquid-mainline/linux
grep -n -B3 -A25 'qcom,smem' /tmp/v4_check.dts | head -60
grep -n -B2 -A35 'qcom,smem' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi | head -80
echo "=== liquid dts overrides ==="
cat $SRC/arch/arm/boot/dts/qcom/qcom-msm8974-liquid.dts
echo "=== smem.c probe ==="
sed -n '1115,1175p' $SRC/drivers/soc/qcom/smem.c
sed -n '1235,1265p' $SRC/drivers/soc/qcom/smem.c