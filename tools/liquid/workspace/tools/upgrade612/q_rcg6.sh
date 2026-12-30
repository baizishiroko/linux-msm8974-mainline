#!/bin/bash
STOCK=/root/msm8974-src/kernel
grep -n 'set_rate_mnd\|RCG_.*OFFSET\|NS_MASK\|CFG_.*SHIFT\|NS_DIV' $STOCK/arch/arm/mach-msm/clock-local2.h $STOCK/arch/arm/mach-msm/clock-local2.c $STOCK/arch/arm/mach-msm/clock.h 2>/dev/null | head -50
sed -n '1,90p' $STOCK/arch/arm/mach-msm/clock-local2.h 2>/dev/null | head -80