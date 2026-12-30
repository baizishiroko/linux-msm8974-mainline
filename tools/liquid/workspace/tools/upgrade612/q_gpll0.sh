#!/bin/bash
SRC=/root/liquid-mainline/linux
grep -n 'GPLL0' $SRC/drivers/clk/qcom/gcc-msm8974.c
sed -n '2588,2605p' $SRC/drivers/clk/qcom/gcc-msm8974.c
grep -rn '#define F(' $SRC/drivers/clk/qcom/
grep -rn 'clk_pll_ops' $SRC/drivers/clk/qcom/clk-pll.c | head -10
grep -n -A40 '^static int clk_pll_enable' $SRC/drivers/clk/qcom/clk-pll.c
grep -rn '0x1480' $SRC/drivers/clk/qcom/gcc-msm8974.c $SRC/arch/arm/mach-msm/ /root/msm8974-src/kernel/arch/arm/mach-msm/clock-8974.c | head -20
echo "=== rpmpd / rpmcc gpll0 ==="
grep -n -i 'gpll0\|cxo' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi | head -20