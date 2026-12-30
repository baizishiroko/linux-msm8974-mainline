#!/usr/bin/env bash
K=/root/msm8974-hh11/msm8974/work/kernel-8974
grep -rn -A 6 -B 2 "8974" "$K/arch/arm/mach-msm/include/mach/msm_iomap.h" | head -40
grep -rn "define MSM_TLMM_BASE\|define MSM_MPM2_PSHOLD_BASE\|define MSM_IMEM_BASE\|define MSM_TMR0_BASE" "$K/arch/arm/mach-msm/include/mach/" | head -30
grep -n "TLMM\|pshold\|ps_hold\|0xfc4ab000\|0xfd510000" "$K/arch/arm/mach-msm/io.c" "$K/arch/arm/mach-msm/msm_iomap-8x60.c" 2>/dev/null | head -30
grep -rn "qpnp_pon_system_pwr_off\|ps_hold" "$K/arch/arm/mach-msm/board-8974.c" 2>/dev/null | head -20
grep -n -B 2 -A 15 "sys-reset" "$K/arch/arm/boot/dts/msm8974"/*.dts* 2>/dev/null | head -40
