#!/usr/bin/env bash
S=/root/liquid-mainline/linux
echo "=== dwc3-qcom compatible ==="
grep -n -A 15 "of_device_id" "$S/drivers/usb/dwc3/dwc3-qcom.c" | tail -25
grep -n "USB30\|USB3_PHY\|USB_HS" "$S/include/dt-bindings/clock/qcom,gcc-msm8974.h" | head -30
echo "=== SPMI macros ==="
grep -rn "SPMI_CMD_EXT_READL\|SPMI_CMD_EXT_WRITEL\|SPMI_CMD_WRITE\b\|SPMI_CMD_READ\b" "$S/include/linux/spmi.h"
echo "=== dwc3 core of_device_id ==="
grep -n -A 15 "of_device_id" "$S/drivers/usb/dwc3/core.c" | tail -20
echo "=== build-liquid .config vs target ==="
grep -E "^CONFIG_(USB|MMC|EXT4|SECURITY_SELINUX|LSM|CMDLINE|ARM_APPENDED|ANDROID_BINDER|REGULATOR_QCOM|QCOM_RPMPD|INTERCONNECT|COMMON_CLK_QCOM|MSM_MMCC)" /root/liquid-mainline/build-liquid/.config | head -80
echo "=== qemu + a12 tools ==="
which qemu-system-arm e2fsck debugfs mcopy 7z
ls -la /root/a12/vendor-policy-rebase-01/repaired/vendor/etc/selinux/ /root/a12/test-secilc/ /tmp/a12_selinux.cpp 2>&1
ls -la /mnt/g/msm8974/out/liquid-a11-offline-03/ /mnt/g/msm8974/tools/a12/ 2>&1 | head -40
