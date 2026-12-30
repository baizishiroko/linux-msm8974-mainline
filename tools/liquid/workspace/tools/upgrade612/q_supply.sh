#!/bin/bash
SRC=/root/liquid-mainline/linux
grep -n -A45 'static int set_supply(' $SRC/drivers/regulator/core.c
grep -n -B5 -A40 'of_get_regulator_supply' $SRC/drivers/regulator/of_regulator.c | head -60
grep -n 'vdd-supply\|vdd_s1\|of_parse_cb\|supply_name' $SRC/drivers/regulator/core.c | head -40