#!/bin/bash
sed -n '210,480p' /tmp/v4_check.dts
echo "=== qcom_smd.c channel creation from DT ==="
grep -n -B5 -A60 'qcom,smd-channels\|qcom,smd-edge' /root/liquid-mainline/linux/drivers/rpmsg/qcom_smd.c | head -120