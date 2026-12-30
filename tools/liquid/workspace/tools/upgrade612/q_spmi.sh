K=/root/msm8974-hh11/msm8974/work/kernel-8974
grep -n "define QPNP_PON_\|define PON_REV2_VALUE\|PON_POWER_OFF_" $K/drivers/platform/msm/qpnp-power-on.c | head -50
grep -n "sys_reset_dev" $K/drivers/platform/msm/qpnp-power-on.c
grep -rn "sys_reset_dev\s*=" $K/drivers/ | head -10
grep -rn "PON_POWER_OFF_WARM_RESET\|PON_POWER_OFF_HARD_RESET" $K/include/ | head -10
grep -rn "define SPMI_ARB_\|CNFG_\|0x800\|0x1000\|0x3000\|0x4000" $K/drivers/spmi/spmi-pmic-arb.c | head -60
