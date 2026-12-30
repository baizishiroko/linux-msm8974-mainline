#!/usr/bin/env bash
S=/root/liquid-mainline/linux
K=/root/msm8974-hh11/msm8974/work/kernel-8974
grep -n -A 45 "pmic_arb_get_core_resources_v2\|pmic_arb_get_version\|pmic_arb_init_apid_v2" "$S/drivers/spmi/spmi-pmic-arb.c" | head -110
grep -n "CNFG" "$S/drivers/spmi/spmi-pmic-arb.c"
grep -n -B 3 -A 35 "qpnp_control_s2_reset\|PON_S2_SRC\|PON_PS_HOLD_RST_CTL" "$K/drivers/platform/msm/qpnp-power-on.c" | head -120
