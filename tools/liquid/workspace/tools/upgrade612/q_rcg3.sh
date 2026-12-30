#!/bin/bash
SRC=/root/liquid-mainline/linux
STOCK=/root/msm8974-src/kernel
grep -rn 'define RCG_\|define CFG_\|define CMD_UPDATE' $SRC/drivers/clk/qcom/ | head -30
grep -rn 'define.*CMD_RCGR\|define.*RCG_NS\|define.*RCG_MDSN\|define.*RCG_NS\|CFG_SRC_DIV' $STOCK/arch/arm/mach-msm/ | head -30
F=$(grep -rln 'set_rate_mnd(' $STOCK/arch/arm/mach-msm/*.c | head -1)
echo "F=$F"
grep -n -A65 '^static int set_rate_mnd' $F | head -80
grep -n -A50 '^static int set_rate_hid' $F | head -65