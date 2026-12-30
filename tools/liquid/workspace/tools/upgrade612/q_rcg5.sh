#!/bin/bash
STOCK=/root/msm8974-src/kernel
grep -rn 'set_rate_mnd' $STOCK/arch/arm/mach-msm/ | head -10
grep -rn 'NS_REG\|MD_REG\|CFG_REG\|NS_MASK\|HID_DIV\|CFG_DIV' $STOCK/arch/arm/mach-msm/clock.h $STOCK/arch/arm/mach-msm/clock-generic.c $STOCK/arch/arm/mach-msm/clock-rcg.c 2>/dev/null | head -40
ls $STOCK/arch/arm/mach-msm/clock*.c