#!/bin/bash
SRC=/root/liquid-mainline/linux
STOCK=/root/msm8974-src/kernel
sed -n '2485,2535p' $STOCK/arch/arm/mach-msm/clock-8974.c
echo "=== 6.12 gpll0 ==="
sed -n '130,195p' $SRC/drivers/clk/qcom/gcc-msm8974.c
echo "=== 6.12 clk-alpha-pll enable lock loop ==="
grep -n -A30 'static int clk_alpha_pll_enable' $SRC/drivers/clk/qcom/clk-alpha-pll.c | head -50
echo "=== stock gdsc clocks in gdsc_usb30 ==="
grep -n -B2 -A25 'gdsc_usb30' $STOCK/arch/arm/mach-msm/gdsc.c $STOCK/arch/arm/mach-msm/board-8974.c $STOCK/arch/arm/mach-msm/clock-8974.c 2>/dev/null | head -40
grep -rn 'gdsc_usb30' $STOCK/arch/arm/mach-msm/*.c | head -20