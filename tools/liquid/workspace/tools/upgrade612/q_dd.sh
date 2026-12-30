#!/bin/bash
SRC=/root/liquid-mainline/linux
grep -n 'devices_deferred\|deferred_probe_work_func\|list_for_each_entry.*deferred' $SRC/drivers/base/dd.c | head -20
grep -n 'CONFIG_DEBUG_FS=' /mnt/g/msm8974/out/upgrade-612-physical-03/kernel.config
grep -n 'debugfs' $SRC/drivers/base/dd.c | head -20