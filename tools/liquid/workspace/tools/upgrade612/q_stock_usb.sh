#!/bin/bash
for d in /root/msm8974-src /root/msm8974-hh11/msm8974 /root/a11/public-34133/android_kernel_samsung_msm8974; do
  echo "=== $d ==="
  ls $d 2>/dev/null | head -10
  ls $d/drivers/usb/otg/ 2>/dev/null | head -40
  ls $d/drivers/usb/dwc3/ 2>/dev/null
done
echo "=== search GDSC 1e84 / usb30 in stock ==="
grep -rn -i 'usb30.*gdsc\|0x1e84\|1e84\|0x1e80\|usb30' /root/msm8974-src/arch/arm/mach-msm/clock-8974.c /root/msm8974-src/arch/arm/mach-msm/gdsc.c /root/msm8974-src/drivers/usb/otg/ 2>/dev/null | head -60
echo "=== ref rongrong 6.7 usb ==="
ls -R /mnt/g/msm8974/ref/rongrong-6.7 2>/dev/null | head -50