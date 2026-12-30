#!/bin/bash
STOCK=/root/msm8974-src/kernel
SRC=/root/liquid-mainline/linux
grep -n -i 'ldo6\|ldo24\|ldoa6\|LDO(' $STOCK/drivers/regulator/qpnp-regulator.c $STOCK/arch/arm/boot/dts/msm8974-pm8941.dtsi $STOCK/arch/arm/boot/dts/*8941* 2>/dev/null | head -30
grep -rn 'l6:\|l24:' $STOCK/arch/arm/boot/dts/ /tmp/stock_runtime.dts 2>/dev/null | head -10
grep -n -A20 'regulator-l6 {' /tmp/stock_runtime.dts
grep -n -A20 'regulator-l24 {' /tmp/stock_runtime.dts
echo "=== 6.12 spmi pmic regulator reg offsets ==="
grep -n 'ldo6\|ldo24\|0x' $SRC/drivers/regulator/qcom_spmi-regulator.c | grep -i 'ldo.*\[\|ldo_range\|pm8941_ldo' | head -30
grep -n 'ldo' $SRC/drivers/regulator/qcom_spmi-regulator.c | grep -i 'VSET_LB\|EN_CTL\|OP_MODE\|1000\|100\|0x' | head -30