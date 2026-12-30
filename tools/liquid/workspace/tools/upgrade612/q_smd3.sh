#!/bin/bash
SRC=/root/liquid-mainline/linux
sed -n '1175,1235p' $SRC/drivers/soc/qcom/smem.c
echo "=== regulators in compiled dtb ==="
grep -n -B3 -A8 'regulators' /tmp/v4_check.dts | head -60
echo "=== SMD RPM channel match / smd channel find ==="
grep -n -B5 -A45 'static int qcom_smd_rpm_probe\|rpm_smd_probe' $SRC/drivers/soc/qcom/smd-rpm.c
grep -n -A40 'qcom_smd_channel_probe\|smd_channel_probe' $SRC/drivers/rpmsg/qcom_smd.c | head -60