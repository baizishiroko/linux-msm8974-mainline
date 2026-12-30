#!/bin/bash
SRC=/root/liquid-mainline/linux
sed -n '1380,1485p' $SRC/drivers/regulator/qcom_smd-regulator.c
echo "=== rpm_smd driver init level ==="
grep -n 'initcall\|module_platform_driver\|builtin_platform_driver' $SRC/drivers/soc/qcom/smd-rpm.c $SRC/drivers/regulator/qcom_smd-regulator.c $SRC/drivers/rpmsg/qcom_smd.c
echo "=== async_synchronize in init/main.c ==="
grep -n -B5 -A20 'async_synchronize_full' $SRC/init/main.c
echo "=== rpm_pm8941_regulators l6 l24 ==="
grep -n -A80 'static const struct rpm_regulator_data rpm_pm8941_regulators' $SRC/drivers/regulator/qcom_smd-regulator.c | head -85