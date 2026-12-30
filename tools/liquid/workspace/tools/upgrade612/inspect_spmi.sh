#!/usr/bin/env bash
S=/root/liquid-mainline/linux
K=/root/msm8974-hh11/msm8974/work/kernel-8974
grep -n 'pmic_arb_read_cmd\|pmic_arb_write_cmd\|pmic_arb_ver_ops_ver_2\|pmic_arb_find_apid\|ver_v2' "$S/drivers/spmi/spmi-pmic-arb.c"
sed -n '395,450p' "$S/drivers/spmi/spmi-pmic-arb.c"
sed -n '500,545p' "$S/drivers/spmi/spmi-pmic-arb.c"
grep -n -A 35 'pmic_arb_offset_v[12]\|pmic_arb_fmt_cmd_v[12]\|pmic_arb_v1_ppid_to_apid\|pmic_arb_v2_ppid_to_apid\|pmic_arb_ver_ops_v[12]' "$S/drivers/spmi/spmi-pmic-arb.c" | head -130
grep -rn -B 3 -A 18 'sys-reset\|pm8941-pon\|qcom,spmi-pmic' "$K/arch/arm/boot/dts/msm8974.dtsi" "$K/arch/arm/boot/dts/msm8974-regulator.dtsi" 2>/dev/null | head -80
grep -n -B 5 -A 20 'sys-reset\|pm8941-pon' "$K/arch/arm/boot/dts/msm8974-pm8941.dtsi" 2>/dev/null | head -50
ls "$K/arch/arm/boot/dts/" | grep -i 8974 | head -20
