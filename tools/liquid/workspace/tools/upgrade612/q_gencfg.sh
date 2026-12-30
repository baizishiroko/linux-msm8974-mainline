#!/bin/bash
SRC=/root/liquid-mainline/linux
STOCK=/root/msm8974-src/kernel
sed -n '25,42p' $SRC/drivers/usb/dwc3/dwc3-qcom.c
sed -n '515,535p' $SRC/drivers/usb/dwc3/dwc3-qcom.c
echo "=== stock GENERAL_CFG bits ==="
grep -rn 'GENERAL_CFG\|BIT(8)\|PIPE_UTMI' $STOCK/drivers/usb/dwc3/dwc3-msm.c | head -30
sed -n '525,545p' $STOCK/drivers/usb/dwc3/dwc3-msm.c
sed -n '1680,1705p' $STOCK/drivers/usb/dwc3/dwc3-msm.c
echo "=== stock vdd dig / ldo voltage defines ==="
grep -n 'USB_SSPHY_1P8_VOL\|USB_HSPHY_1P8_VOL\|USB_HSPHY_3P3_VOL\|USB_SSPHY_HPM\|dwc3_ssusb_config_vddcx' $STOCK/drivers/usb/dwc3/dwc3-msm.c | head -30
sed -n '1220,1280p' $STOCK/drivers/usb/dwc3/dwc3-msm.c