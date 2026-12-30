#!/bin/bash
SRC=/root/liquid-mainline/linux
echo "=== qcom-wdt offsets ==="
grep -n 'WDT_' $SRC/drivers/watchdog/qcom-wdt.c | head -30
sed -n '1,140p' $SRC/drivers/watchdog/qcom-wdt.c
echo "=== clk-branch wait ==="
sed -n '1,120p' $SRC/drivers/clk/qcom/clk-branch.c
echo "=== clk-rcg2 update ==="
grep -n -A35 'update_config\|clk_rcg2_configure' $SRC/drivers/clk/qcom/clk-rcg2.c | head -90