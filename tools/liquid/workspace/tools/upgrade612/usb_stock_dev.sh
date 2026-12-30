echo "=== USB sysfs topology on stock ==="
ls -l /sys/bus/usb/devices/ 2>/dev/null
for d in /sys/bus/usb/devices/*; do
  echo "== $d =="
  cat $d/product 2>/dev/null
  cat $d/uevent 2>/dev/null
done
echo "=== usb controller drivers in /sys/devices ==="
ls -l /sys/bus/platform/devices/ | grep -i -E "usb|dwc|f920|f9a5|android_usb|ci_hdrc|msm_hsusb"
echo "=== current adb usb driver ==="
ls /sys/class/android_usb/android0/ 2>/dev/null
cat /sys/class/android_usb/android0/functions 2>/dev/null
readlink -f /sys/class/android_usb/android0/device 2>/dev/null
ls -l /sys/bus/platform/drivers/dwc3* /sys/bus/platform/drivers/usb* /sys/bus/platform/drivers/dwc3-msm* 2>/dev/null