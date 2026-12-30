#!/usr/bin/env bash
set -u
IMG=/root/a12/liquid-a12-02/candidate.img
VEND=/mnt/g/msm8974/out/liquid-a11-offline-03/system.raw.img
echo "=== product selinux ==="
debugfs -R 'ls -l /system/product/etc/selinux' $IMG 2>/dev/null
debugfs -R 'ls -l /system/product/etc/selinux/mapping' $IMG 2>/dev/null
debugfs -R 'ls -l /system/system_ext/etc/selinux/mapping' $IMG 2>/dev/null
echo "=== symlinks ==="
for p in /bin /etc /product /system_ext /system/vendor /system/system_ext /system/product /system/bin /vendor/bin /system/bin/sh /system/bin/toybox; do
  echo -n "$p: "
  debugfs -R "stat $p" $IMG 2>/dev/null | grep -E 'Type:|Fast link' | tr '\n' ' '
  echo
done
echo "=== sha files content ==="
for p in /system/etc/selinux/plat_sepolicy_and_mapping.sha256 /system/system_ext/etc/selinux/system_ext_sepolicy_and_mapping.sha256 /system/product/etc/selinux/product_sepolicy_and_mapping.sha256; do
  echo -n "$p: "
  debugfs -R "cat $p" $IMG 2>/dev/null
  echo " (rc=$?)"
done
echo "=== A11 vendor ==="
debugfs -R 'ls -l /vendor' $VEND 2>/dev/null
debugfs -R 'cat /vendor/etc/selinux/plat_sepolicy_vers.txt' $VEND 2>/dev/null | xxd
debugfs -R 'ls -l /vendor/etc/selinux' $VEND 2>/dev/null
debugfs -R 'ls -l /vendor/etc' $VEND 2>/dev/null | head -50
echo "=== build.prop ==="
debugfs -R 'cat /system/build.prop' $IMG 2>/dev/null
echo "=== init.environ.rc ==="
debugfs -R 'cat /init.environ.rc' $IMG 2>/dev/null
echo "=== fstab in system/etc & vendor ==="
debugfs -R 'ls -l /system/etc' $IMG 2>/dev/null | grep -i fstab
debugfs -R 'ls -l /vendor/etc' $VEND 2>/dev/null | grep -i fstab
debugfs -R 'cat /vendor/etc/fstab.qcom' $VEND 2>/dev/null
debugfs -R 'cat /vendor/etc/fstab.msm8974' $VEND 2>/dev/null
