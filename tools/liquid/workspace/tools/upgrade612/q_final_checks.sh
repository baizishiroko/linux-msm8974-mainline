#!/bin/bash
SRC=/root/liquid-mainline/linux
STOCK=/root/msm8974-src/kernel
echo "=== force_legacy_kthread ==="
grep -n -B3 -A30 'force_legacy_kthread' $SRC/kernel/printk/printk.c | head -50
echo "=== dwc3_get_clocks rest ==="
sed -n '1987,2055p' $SRC/drivers/usb/dwc3/core.c
echo "=== GCC_XO_CLK in gcc-msm8974.c ==="
grep -n 'GCC_XO_CLK' $SRC/drivers/clk/qcom/gcc-msm8974.c
grep -n -B5 -A15 'static struct clk_regmap gcc_xo_clk\|gcc_xo_clk ' $SRC/drivers/clk/qcom/gcc-msm8974.c | head -40
echo "=== stock msm_watchdog_v2 regs ==="
grep -n 'WDT_.*OFFSET\|WATCHDOG_\|WDT_RST\|WDT_EN\|BARK\|BITE\|0x38\|0x40\|0x04\|0x08' $STOCK/arch/arm/mach-msm/msm_watchdog_v2.c | head -40
echo "=== stock watchdog ioremap ==="
grep -n -A15 'wdt_base\|of_iomap\|ioremap' $STOCK/arch/arm/mach-msm/msm_watchdog_v2.c | head -40