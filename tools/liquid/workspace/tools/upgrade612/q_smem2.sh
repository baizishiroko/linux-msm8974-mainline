#!/bin/bash
SRC=/root/liquid-mainline/linux
echo "=== smem hwlock / toc ==="
sed -n '1050,1118p' $SRC/drivers/soc/qcom/smem.c
grep -n -A35 'static int qcom_smem_map_toc' $SRC/drivers/soc/qcom/smem.c
echo "=== tcsr_mutex in dtsi & config ==="
grep -n -B2 -A12 'tcsr_mutex' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi
grep -n 'HWSPINLOCK\|HWSPINLOCK_QCOM' /mnt/g/msm8974/out/upgrade-612-physical-03/kernel.config $SRC/drivers/hwspinlock/Kconfig
echo "=== rpm-requests node children types in qcom-msm8974.dtsi ==="
sed -n '135,235p' $SRC/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi