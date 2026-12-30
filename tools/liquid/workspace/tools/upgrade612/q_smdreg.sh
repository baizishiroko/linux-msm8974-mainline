#!/bin/bash
SRC=/root/liquid-mainline/linux
F=$(find $SRC/drivers/regulator -name '*smd*' | head -3)
echo "$F"
grep -n -A3 'compatible\|qcom,rpm-pm8941\|qcom,rpm-pm8841\|\.name\|reg =\|of_property_read_u32' $SRC/drivers/regulator/qcom_smd-regulator.c | head -120
echo "=== stock rpm-smd.c node name matching ==="
grep -n -A30 'of_match\|qcom,resource-name\|qcom,resource-id\|regulator-name' /mnt/g/msm8974/kernel-patches/rpm-smd.c | head -60