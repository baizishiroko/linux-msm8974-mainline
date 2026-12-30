#!/usr/bin/env bash
S=/root/liquid-mainline/linux
grep -n -A 45 "pmic_arb_get_core_resources_v1\|pmic_arb_init_apid_v1" "$S/drivers/spmi/spmi-pmic-arb.c" | head -100
grep -n -A 30 "version = readl_relaxed" "$S/drivers/spmi/spmi-pmic-arb.c"
