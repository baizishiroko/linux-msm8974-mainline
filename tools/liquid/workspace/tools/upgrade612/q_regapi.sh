#!/bin/bash
SRC=/root/liquid-mainline/linux
grep -n 'regulator_get_by_name\|EXPORT_SYMBOL.*regulator_get' $SRC/drivers/regulator/core.c | head -20
grep -n 'regulator_get_by_name\|regulator_get_exclusive' $SRC/include/linux/regulator/consumer.h