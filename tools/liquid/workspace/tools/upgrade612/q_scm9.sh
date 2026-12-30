#!/bin/bash
STOCK=/root/msm8974-src/kernel
SRC=/root/liquid-mainline/linux
grep -rn 'SCM_SVC_BOOT\|WDog\|WDOG_DEBUG\|wdog' $STOCK/arch/arm/mach-msm/include/mach/scm.h $STOCK/arch/arm/mach-msm/include/mach/scm-io.h $STOCK/include/linux/scm.h $STOCK/drivers/firmware/scm.c $STOCK/arch/arm/mach-msm/scm.c 2>/dev/null | head -50
grep -rn 'define.*CMD.*0x.*9\|BOOT.*CMD\|SCM_SVC_BOOT' $STOCK/arch/arm/ $STOCK/include/ 2>/dev/null | grep -i 'boot' | head -40
echo "=== wdt node in mainline dtsi ==="
grep -n -B3 -A20 'f9017000\|wdt@' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi
echo "=== wdt node in stock dts ==="
grep -n -B3 -A20 'f9017000\|qcom,wdt' $STOCK/arch/arm/boot/dts/msm8974.dtsi /tmp/stock_runtime.dts 2>/dev/null | head -50