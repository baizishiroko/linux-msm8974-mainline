
S=/root/liquid-mainline/linux
grep -n 'pmic_arb_read_cmd\|pmic_arb_write_cmd\|pmic_arb_ver_ops_ver_2\|find_apid\|ver_v2' /drivers/spmi/spmi-pmic-arb.c
sed -n '200,390p' /drivers/spmi/spmi-pmic-arb.c
grep -n 'sys_reset\|pon@' /mnt/g/msm8974/device/qcom/msm8974-liquid/dts/decompiled-liquid-v2.dts | head -10
