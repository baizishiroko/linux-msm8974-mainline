#!/bin/bash
SRC=/root/liquid-mainline/linux
ls -la $SRC/arch/arm/boot/dts/qcom/*liquid*
echo "=== liquid dts usb/sdhc ==="
grep -n -i -A30 'usb\|sdhc\|sdcc\|dwc3' $SRC/arch/arm/boot/dts/qcom/*liquid* | head -150
echo "=== gcc usb30 freq/rcg ==="
sed -n '180,215p' $SRC/drivers/clk/qcom/gcc-msm8974.c
sed -n '955,985p' $SRC/drivers/clk/qcom/gcc-msm8974.c
echo "=== gcc 0x1e84 usage ==="
grep -n '0x1e84\|0x1e80\|1e84' $SRC/drivers/clk/qcom/gcc-msm8974.c
echo "=== power domains in gcc ==="
grep -n -B2 -A15 'usb_hs_hsic_gdsc' $SRC/drivers/clk/qcom/gcc-msm8974.c
echo "=== nbcon / printk kthread ==="
grep -n 'CON_NBCON\|CON_LEGACY\|console_kthreads\|printk_kthreads' $SRC/kernel/printk/printk.c | head -30