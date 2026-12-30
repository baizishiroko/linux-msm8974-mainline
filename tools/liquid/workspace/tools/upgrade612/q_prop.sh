#!/bin/bash
SRC=/root/liquid-mainline/linux
grep -n 'hsphy_interface\|ref-clock-period\|disable_scramble' $SRC/drivers/usb/dwc3/core.c | head -20
grep -n 'USB30_MASTER_CBCR\|SYS_NOC_USB3_AXI_CBCR\|USB30_SLEEP_CBCR\|USB30_MOCK_UTMI_CBCR\|USB_30_BCR' /root/msm8974-src/kernel/arch/arm/mach-msm/clock-8974.c | head -20