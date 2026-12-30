#!/bin/bash
SRC=/root/liquid-mainline/linux
sed -n '3640,3730p' $SRC/kernel/printk/printk.c
grep -n 'printk_kthreads_check_locked\|printk_kthreads_running =' $SRC/kernel/printk/*.c