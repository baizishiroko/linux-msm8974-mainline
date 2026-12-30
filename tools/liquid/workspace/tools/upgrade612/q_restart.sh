#!/usr/bin/env bash
set -e
K=/root/msm8974-hh11/msm8974/work/kernel-8974
grep -rn "define MSM_TLMM_BASE\|define MSM_TMR0_BASE\|define MSM_IMEM_BASE\|MSM_MPM2_PSHOLD_BASE" $K/arch/arm/mach-msm/include/mach/ $K/arch/arm/mach-msm/board-8974*.c 2>/dev/null | head -30
sed -n '245,455p' $K/arch/arm/mach-msm/restart.c
grep -rn "void pm8xxx_reset_pwr_off\|qpnp_pon_system_pwr_off" $K/drivers/ | head -5
