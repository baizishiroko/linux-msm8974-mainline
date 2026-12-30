#!/usr/bin/env bash
S=/root/liquid-mainline/linux
grep -n "s1 {\|s3 {\|l20 {\|l6 {\|l24 {\|regulators" "$S/arch/arm/boot/dts/qcom/pm8841.dtsi" "$S/arch/arm/boot/dts/qcom/pm8941.dtsi"
grep -n "rpm-pm8941\|regulators" "$S/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi"
grep -n "hsphy-interface\|usb-phy\|usb2-phy" "$S/drivers/usb/dwc3/core.c" | head -20
grep -E "CONFIG_PHY_QCOM_USB|CONFIG_NOP_USB|CONFIG_USB_PHY|CONFIG_SERIAL_MSM_CONSOLE|CONFIG_PHY_QCOM" /root/liquid-mainline/build-liquid/.config
