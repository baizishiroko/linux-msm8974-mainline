#!/bin/bash
SRC=/root/liquid-mainline/linux
echo "=== dwc3-qcom probe_type ==="
grep -n 'probe_type\|PROBE_PREFER\|platform_driver' $SRC/drivers/usb/dwc3/dwc3-qcom.c
grep -n -A30 'dwc3_qcom_interconnect_init' $SRC/drivers/usb/dwc3/dwc3-qcom.c | head -45
echo "=== dwc3 driver init level ==="
grep -n 'initcall\|module_' $SRC/drivers/usb/dwc3/core.c $SRC/drivers/usb/dwc3/dwc3.c $SRC/drivers/usb/dwc3/gadget.c 2>/dev/null | head -20
echo "=== sdhci-msm probe defer dependencies ==="
grep -n 'regulator_get\|devm_regulator\|clk_get\|of_clk\|interconnect\|icc_\|probe_type\|initcall' $SRC/drivers/mmc/host/sdhci-msm.c | head -50
echo "=== rpm-requests node children in dtsi ==="
sed -n '135,165p' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi
grep -n -B2 -A25 'rpm_requests' /tmp/v4_check.dts | head -50