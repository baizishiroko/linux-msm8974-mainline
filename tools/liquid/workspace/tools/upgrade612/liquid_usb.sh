# LIQUID daily default: pure FunctionFS ADB on PID 0x4ee7 (no ACM, no ttyGS0 console).
log_usb() { echo "LQ_USB $*" > /dev/kmsg; }

# Keep Android Awake and keyguard disabled after boot (non-blocking).
(
    i=0
    while [ "$(getprop sys.boot_completed)" != 1 ] && [ "$i" -lt 180 ]; do
        i=$((i + 1))
        sleep 1
    done
    settings put system screen_off_timeout 1800000 >/dev/null 2>&1
    settings put global stay_on_while_plugged_in 3 >/dev/null 2>&1
    svc power stayon true >/dev/null 2>&1
    locksettings set-disabled true >/dev/null 2>&1
    input keyevent KEYCODE_WAKEUP >/dev/null 2>&1
    sleep 10
    locksettings set-disabled true >/dev/null 2>&1
    log_usb "keepawake done timeout=$(settings get system screen_off_timeout 2>/dev/null) stayon=$(settings get global stay_on_while_plugged_in 2>/dev/null)"
) &

i=0
while [ "$i" -lt 20 ]; do
    UDC=$(ls /sys/class/udc 2>/dev/null | head -n 1)
    [ -n "$UDC" ] && break
    i=$((i + 1))
    sleep 1
done
[ -n "$UDC" ] || { log_usb "failed=no_udc"; exit 0; }
if [ -f /sys/module/g_serial/parameters/enable ]; then
    echo 0 > /sys/module/g_serial/parameters/enable 2>/dev/null
fi
grep -q ' /config configfs ' /proc/mounts || mount -t configfs configfs /config
G=/config/usb_gadget/g1
C=$G/configs/b.1
FFS=/dev/usb-ffs/adb
mkdir -p "$G/strings/0x409" "$C/strings/0x409"

# Single initial unbind only; never rebind in a loop.
if [ -n "$(cat "$G/UDC")" ]; then
    echo '' > "$G/UDC"
fi
rm -f "$C/f2" "$C/f1"
SER=$(getprop ro.serialno)
[ -n "$SER" ] || SER=LIQUID8974

# Pure ADB: PID 0x4ee7 is the standard Android adb-only ID (oem3.inf has 4EE7).
echo 0x18d1 > "$G/idVendor"
echo 0x4ee7 > "$G/idProduct"
echo 0x0200 > "$G/bcdUSB"
echo 0x00 > "$G/bDeviceClass"
echo 0x00 > "$G/bDeviceSubClass"
echo 0x00 > "$G/bDeviceProtocol"
echo Liquid > "$G/strings/0x409/manufacturer"
echo 'LIQUID ADB' > "$G/strings/0x409/product"
echo "$SER" > "$G/strings/0x409/serialnumber"
echo 0x80 > "$C/bmAttributes"
echo 500 > "$C/MaxPower"

mkdir -p "$G/functions/ffs.adb" "$FFS"
grep -q ' /dev/usb-ffs/adb functionfs ' /proc/mounts ||
    mount -t functionfs -o uid=2000,gid=2000,rmode=0770,fmode=0660 adb "$FFS"
[ -e "$FFS/ep0" ] || { log_usb "failed=no_ep0"; exit 0; }
setprop sys.usb.configfs 1

# Restart an already-running adbd so it re-opens FunctionFS ep0.
if [ "$(getprop init.svc.adbd)" = "running" ]; then
    setprop ctl.stop adbd
    j=0
    while [ "$(getprop init.svc.adbd)" != "stopped" ] && [ "$j" -lt 10 ]; do
        j=$((j + 1))
        sleep 1
    done
fi
setprop sys.usb.ffs.ready 0
ln -s "$G/functions/ffs.adb" "$C/f1"
setprop sys.usb.config adb
setprop ctl.start adbd
i=0
while [ "$(getprop sys.usb.ffs.ready)" != 1 ] && [ "$i" -lt 15 ]; do
    i=$((i + 1))
    sleep 1
done
READY=$(getprop sys.usb.ffs.ready)
echo adb > "$C/strings/0x409/configuration" 2>/dev/null
echo "$UDC" > "$G/UDC"
[ "$(cat "$G/UDC")" = "$UDC" ] || { log_usb "failed=udc_bind"; exit 0; }
setprop sys.usb.state adb
log_usb "bound=adb-only udc=$UDC ready=$READY pid=4ee7 adbd=$(getprop init.svc.adbd)"
exit 0
