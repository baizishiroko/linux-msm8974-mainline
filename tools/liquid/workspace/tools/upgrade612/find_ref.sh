#!/bin/bash
for d in ref docs kernel-patches device audit logs scratch tools; do
  echo "=== $d ==="
  ls /mnt/g/msm8974/$d 2>/dev/null | head -30
done
find /mnt/g/msm8974 -maxdepth 4 -iname '*dwc3*' -o -iname '*usb*msm*' -o -iname '*qscratch*' -o -iname '*gcc-msm8974*' 2>/dev/null | head -40
find /root /opt /tmp -maxdepth 4 -iname '*3.4*' -o -iname '*android_kernel*' -o -iname '*msm8974*' 2>/dev/null | head -40