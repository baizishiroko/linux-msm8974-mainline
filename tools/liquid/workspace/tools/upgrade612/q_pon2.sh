#!/usr/bin/env bash
K=/root/msm8974-hh11/msm8974/work/kernel-8974
grep -n "TLMM\|IMEM\|TMR0\|MPM" "$K/arch/arm/mach-msm/include/mach/msm_iomap-8974.h" | head -20
sed -n '290,315p' "$K/arch/arm/mach-msm/io.c"
grep -n -A 35 "void pm8xxx_reset_pwr_off" "$K/drivers/" -r | head -50
grep -n -A 30 "static int qpnp_control_s2_reset" "$K/drivers/platform/msm/qpnp-power-on.c"
grep -n -B 3 -A 12 "pshold" /root/liquid-mainline/linux/arch/arm/boot/dts/qcom/qcom-msm8974.dtsi
