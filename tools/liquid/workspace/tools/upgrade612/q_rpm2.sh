#!/bin/bash
SRC=/root/liquid-mainline/linux
grep -rn 'of_clk_set_defaults' $SRC/include/linux/ $SRC/drivers/clk/ 2>/dev/null | head -5
grep -n 'RPM_SMD_CXO_D1\b\|RPM_SMD_CXO_A\b' $SRC/include/dt-bindings/clock/qcom,rpmcc.h
grep -n 'rpm_clk_msm8974\|cxo_d1\|cxo_a ' $SRC/drivers/clk/qcom/clk-smd-rpm.c | head -30
echo "=== 3.4 cxo_otg vs cxo_dwc3 ==="
sed -n '700,715p' /root/msm8974-src/kernel/arch/arm/mach-msm/clock-8974.c