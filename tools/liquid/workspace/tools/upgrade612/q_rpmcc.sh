#!/bin/bash
SRC=/root/liquid-mainline/linux
grep -n 'XO\|CXO\|USB' $SRC/include/dt-bindings/clock/qcom,rpmcc.h | head -40
echo "=== of_clk_set_defaults callers ==="
grep -rn 'of_clk_set_defaults' $SRC/drivers/ $SRC/include/ | head -10
echo "=== rpm_clk_msm8974 cxo names ==="
grep -n -B2 -A5 'RPM_SMD_XO_CLK_SRC\|RPM_SMD_CXO' $SRC/drivers/clk/qcom/clk-smd-rpm.c | head -50
echo "=== rongrong liquid dts usb if any ==="
find /root/liquid-rongrong -maxdepth 5 -name '*msm8974*' -o -name '*liquid*' 2>/dev/null | head -20