#!/bin/bash
STOCK=/root/msm8974-src/kernel
sed -n '195,240p' $STOCK/arch/arm/mach-msm/msm_watchdog_v2.c
grep -rn 'SCM_SVC_SEC_WDOG_DIS\|scm_call_atomic2(SCM_SVC_BOOT' $STOCK/arch/arm/mach-msm/ | head -20