#!/bin/bash
STOCK=/root/msm8974-src/kernel
grep -rn '^static int set_rate_mnd' $STOCK/arch/arm/mach-msm/ | head -5
F=$(grep -rln '^static int set_rate_mnd' $STOCK/arch/arm/mach-msm/ | head -1)
echo "F=$F"
sed -n '20,80p' /root/liquid-mainline/linux/drivers/clk/qcom/clk-rcg2.c
grep -n -A55 '^static int set_rate_mnd' $F | head -65
grep -n -A45 '^static int set_rate_hid' $F | head -55