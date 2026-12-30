#!/bin/bash
SRC=/root/liquid-mainline/linux
STOCK=/root/msm8974-src/kernel
echo "=== soc node name ==="
grep -n -A5 'soc:' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi | head -10
grep -n -A5 'gcc: gcc@' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi | head -10
echo "=== dwc3-qcom compatible & of_register ==="
grep -n -A15 'of_device_id\|dwc3_qcom_of_register_core' $SRC/drivers/usb/dwc3/dwc3-qcom.c | head -80
echo "=== dwc3 core clocks ==="
grep -n -B3 -A25 'dwc3_get_clocks\|clk_names\|ref.*utmi' $SRC/drivers/usb/dwc3/core.c | head -90
echo "=== stock dwc3-msm probe & clocks & phy ==="
sed -n '1470,1540p' $STOCK/drivers/usb/dwc3/dwc3-msm.c
grep -n -A90 'static int dwc3_msm_probe' $STOCK/drivers/usb/dwc3/dwc3-msm.c | head -120
echo "=== stock clk names in dwc3-msm ==="
grep -n 'devm_clk_get\|of_clk_get\|clk_get(\|regulator_get\|hsphy_init_seq\|qcom,hsphy' $STOCK/drivers/usb/dwc3/dwc3-msm.c | head -60