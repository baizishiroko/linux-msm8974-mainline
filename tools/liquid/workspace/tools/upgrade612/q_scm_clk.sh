#!/bin/bash
SRC=/root/liquid-mainline/linux
STOCK=/root/msm8974-src/kernel
echo "=== SCM_SVC_BOOT cmd 9 ==="
grep -rn 'SCM_SVC_BOOT\|define.*BOOT.*CMD\|0x9.*wdog\|wdog_debug\|WDOG_DEBUG' $SRC/include/linux/qcom_scm.h $SRC/drivers/firmware/qcom_scm.c $STOCK/drivers/firmware/scm.c $STOCK/arch/arm/mach-msm/include/mach/scm-io.h 2>/dev/null | head -40
grep -rn 'cmd.*9\|SCM_SVC_BOOT' $STOCK/arch/arm/mach-msm/scm.c $STOCK/drivers/watchdog/ 2>/dev/null | head -30
echo "=== gcc-msm8974.h USB30 / XO ==="
grep -n 'XO\|USB30\|USB_30' $SRC/include/dt-bindings/clock/qcom,gcc-msm8974.h
echo "=== sleep_clk in dtsi ==="
grep -n -B2 -A12 'sleep_clk:' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi
echo "=== 6.12 gpll0 def ==="
grep -n -B5 -A25 'static struct clk_pll gpll0\b' $SRC/drivers/clk/qcom/gcc-msm8974.c
echo "=== F macro in clk.h ==="
grep -rn '#define F(' $SRC/drivers/clk/qcom/clk.h
sed -n '20,45p' $SRC/drivers/clk/qcom/clk.h
echo "=== stock tz wdog / qcom_scm boot ==="
grep -rn -i 'wdog\|watchdog' $STOCK/drivers/firmware/scm.c $STOCK/arch/arm/mach-msm/pm*.c 2>/dev/null | head -30