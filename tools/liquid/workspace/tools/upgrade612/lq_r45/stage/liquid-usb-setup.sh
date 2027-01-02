#!/system/bin/sh
# Ensure BootReceiver tracefs instance exists on 32-bit-only LIQUID (prevents RescueParty WTF).
mkdir /sys/kernel/tracing/instances/bootreceiver 2>/dev/null
chmod 0755 /sys/kernel/tracing /sys/kernel/tracing/instances 2>/dev/null
chown -R system:system /sys/kernel/tracing/instances/bootreceiver 2>/dev/null
chmod 0700 /sys/kernel/tracing/instances/bootreceiver 2>/dev/null
echo 1 > /sys/kernel/tracing/instances/bootreceiver/buffer_size_kb 2>/dev/null
echo 1 > /sys/kernel/tracing/instances/bootreceiver/events/error_report/error_report_end/enable 2>/dev/null
# LIQUID USB policy (r45): synchronous, no background subshells.
log_usb() { echo "LQ_USB $*" > /dev/kmsg; }

if [ "$#" -gt 0 ]; then
    exit 0
fi

if grep -qw androidboot.liquid_serial=1 /proc/cmdline; then
    echo "LQ_SERIAL_CONSOLE_ACTIVE" > /dev/kmsg
    setprop ctl.stop console
    setprop ctl.start lq_serial_shell
    log_usb "mode=serial-trial skipped_configfs"
    exit 0
fi

if [ -f /sys/module/g_serial/parameters/enable ]; then
    echo 0 > /sys/module/g_serial/parameters/enable 2>/dev/null
fi

grep -q ' /config configfs ' /proc/mounts || mount -t configfs configfs /config

i=0
UDC=""
while [ "$i" -lt 20 ]; do
    UDC=$(ls /sys/class/udc 2>/dev/null | head -n 1)
    [ -n "$UDC" ] && break
    i=$((i + 1))
    sleep 1
done
[ -n "$UDC" ] || { log_usb "failed=no_udc"; exit 0; }
setprop sys.usb.controller "$UDC"

G=/config/usb_gadget/g1
C=$G/configs/b.1
FFS=/dev/usb-ffs/adb

# Stop adbd first so ep0 closes and FFS resets cleanly before rebuilding.
setprop ctl.stop adbd
setprop sys.usb.ffs.ready 0
setprop sys.usb.configfs 1

i=0
while [ "$i" -lt 30 ]; do
    ST=$(getprop init.svc.adbd)
    if [ "$ST" = "stopped" ] || [ -z "$ST" ]; then
        break
    fi
    i=$((i + 1))
    sleep 0.2
done

mkdir -p "$G/strings/0x409" "$C/strings/0x409" "$G/functions/ffs.adb"
mkdir -p /dev/usb-ffs /dev/usb-ffs/adb
chmod 0770 /dev/usb-ffs /dev/usb-ffs/adb
chown shell shell /dev/usb-ffs /dev/usb-ffs/adb 2>/dev/null

if ! grep -q ' /dev/usb-ffs/adb functionfs ' /proc/mounts; then
    mount -t functionfs -o uid=2000,gid=2000,rmode=0770,fmode=0660 adb "$FFS"
fi
[ -e "$FFS/ep0" ] || { log_usb "failed=no_ep0"; exit 0; }
chmod 0660 "$FFS/ep0" 2>/dev/null
chown shell shell "$FFS/ep0" 2>/dev/null

# Unbind and remove stale function links while unbound.
[ -n "$(cat "$G/UDC" 2>/dev/null)" ] && echo "" > "$G/UDC"
rm -f "$C/f1" "$C/f2" "$C/f3"

echo 0x18d1 > "$G/idVendor"
echo 0x4ee7 > "$G/idProduct"
echo 0x0200 > "$G/bcdUSB"
echo 0x00 > "$G/bDeviceClass"
echo 0x00 > "$G/bDeviceSubClass"
echo 0x00 > "$G/bDeviceProtocol"
echo Liquid > "$G/strings/0x409/manufacturer"
echo 'LIQUID ADB' > "$G/strings/0x409/product"
SER=$(getprop ro.serialno)
[ -n "$SER" ] || SER=LIQUID8974
echo "$SER" > "$G/strings/0x409/serialnumber"
echo adb > "$C/strings/0x409/configuration"
echo 0x80 > "$C/bmAttributes"
echo 500 > "$C/MaxPower"

# Link f1 while unbound (configfs puts it in cfg->func_list; bound at UDC bind).
ln -s "$G/functions/ffs.adb" "$C/f1"
setprop sys.usb.config adb
setprop persist.sys.usb.config adb
setprop sys.usb.ffs.ready 0

# sys.usb.config=adb trigger in init.usb.configfs.rc starts adbd.
i=0
while [ "$i" -lt 75 ]; do
    R=$(getprop sys.usb.ffs.ready)
    [ "$R" = "1" ] && break
    i=$((i + 1))
    sleep 0.2
done

if [ "$(getprop sys.usb.ffs.ready)" = "1" ]; then
    echo "$UDC" > "$G/UDC"
    log_usb "bound=adb-only udc=$UDC pid=4ee7 ffs_ready=1"
else
    log_usb "failed=ffs_timeout adbd=$(getprop init.svc.adbd) ffs_ready=$(getprop sys.usb.ffs.ready) (guard will retry)"
fi
exit 0
