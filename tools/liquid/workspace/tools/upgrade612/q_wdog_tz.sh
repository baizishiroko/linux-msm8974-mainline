#!/bin/bash
STOCK=/root/msm8974-src/kernel
cat $STOCK/arch/arm/mach-msm/wdog_debug.c | head -80
sed -n '790,835p' $STOCK/arch/arm/mach-msm/sec_debug.c
grep -rn 'SCM_SVC_SEC_WDOG' $STOCK/arch/arm/ | head -10
grep -n -A40 'msm_restart\|msm_power_off\|msm_pm_power_off' $STOCK/arch/arm/mach-msm/restart.c 2>/dev/null | head -120