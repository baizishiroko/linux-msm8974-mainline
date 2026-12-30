#!/bin/bash
SRC=/root/liquid-mainline/linux
STOCK=/root/msm8974-src/kernel
echo "=== 6.12 clk-branch.h ==="
sed -n '1,80p' $SRC/drivers/clk/qcom/clk-branch.h
echo "=== 6.12 clk_rcg2_branch_ops in gcc-msm8974 ==="
grep -n -B15 'usb30_master_clk_src\|usb30_mock_utmi_clk_src' $SRC/drivers/clk/qcom/gcc-msm8974.c | grep -E 'static struct|ops|cmd_rcgr|flags'
echo "=== stock clock-8974 usb30 ==="
grep -rn 'usb30_master_clk\|usb30_mock_utmi\|usb30_gdsc\|gdsc_usb30\|usb_30_bcr' $STOCK/arch/arm/mach-msm/clock-8974.c $STOCK/arch/arm/mach-msm/clock-gcc-8974.c $STOCK/arch/arm/mach-msm/gdsc.c 2>/dev/null | head -50
echo "=== stock gdsc_enable ==="
grep -n -A60 'int gdsc_enable\|static int gdsc_enable\|gdsc_enable(' $STOCK/arch/arm/mach-msm/gdsc.c 2>/dev/null | head -80
echo "=== kernel-patches gdsc.c ==="
grep -n -A50 'gdsc_enable' /mnt/g/msm8974/kernel-patches/gdsc.c 2>/dev/null | head -80