#!/bin/bash
SRC=/root/liquid-mainline/linux
STOCK=/root/msm8974-src/kernel
grep -n 'RCG_.*OFFSET\|CFG_.*SHIFT\|CFG_.*MASK\|CFG_MODE\|CMD_UPDATE' $SRC/drivers/clk/qcom/clk-rcg.h
echo "=== 3.4 rcg reg defs ==="
grep -rn 'RCG_.*OFFSET\|RCG_CFG_\|CFG_SRC\|RCG_MODE\|NS_REG\|CMD_RCGR' $STOCK/arch/arm/mach-msm/clock.h $STOCK/arch/arm/mach-msm/clock.c | head -60
echo "=== stock set_rate_mnd / set_rate_hid ==="
grep -n -A70 '^static int set_rate_mnd' $STOCK/arch/arm/mach-msm/clock.c | head -90
grep -n -A60 '^static int set_rate_hid' $STOCK/arch/arm/mach-msm/clock.c | head -70