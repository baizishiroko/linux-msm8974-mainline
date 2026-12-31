#!/system/bin/sh
# LIQUID owns g1. The stock Android configfs property handlers are disabled.
log_usb() { echo "LQ_USB $*" > /dev/kmsg; }
fatal() { log_usb "failed=$1"; exit 1; }
G=/config/usb_gadget/g1
C=$G/configs/b.1
A=$G/functions/acm.gs0
FFS=/dev/usb-ffs/adb

# Keep the diagnostic link alive through screen blanking on temporary boots.
if grep -Eq '(^| )liquid_rescue[.]rescue_seconds=[1-9][0-9]*( |$)' /proc/cmdline &&
        [ -w /sys/power/wake_lock ]; then
    echo 'liquid_usb_trial 900000000000' > /sys/power/wake_lock && log_usb 'window=900'
fi

i=0
while [ "$i" -lt 20 ]; do
    UDC=$(ls /sys/class/udc 2>/dev/null | head -n 1)
    [ -n "$UDC" ] && break
    i=$((i + 1))
    sleep 1
done
[ -n "$UDC" ] || fatal no_udc
if [ -f /sys/module/g_serial/parameters/enable ]; then
    echo 0 > /sys/module/g_serial/parameters/enable || fatal g_serial
fi
grep -q ' /config configfs ' /proc/mounts || mount -t configfs configfs /config || fatal configfs
mkdir -p "$G/strings/0x409" "$C/strings/0x409" || fatal gadget
if [ -n "$(cat "$G/UDC")" ]; then
    echo '' > "$G/UDC" || fatal unbind
fi
rm -f "$C/f2" "$C/f1" || fatal unlink
SER=$(getprop ro.serialno)
[ -n "$SER" ] || SER=LIQUID8974
configure() {
    echo 0x18d1 > "$G/idVendor" &&
    echo 0x4ee2 > "$G/idProduct" &&
    echo 0x0200 > "$G/bcdUSB" &&
    echo 0xef > "$G/bDeviceClass" &&
    echo 0x02 > "$G/bDeviceSubClass" &&
    echo 0x01 > "$G/bDeviceProtocol" &&
    echo Liquid > "$G/strings/0x409/manufacturer" &&
    echo 'LIQUID ADB ACM' > "$G/strings/0x409/product" &&
    echo "$SER" > "$G/strings/0x409/serialnumber" &&
    echo 0x80 > "$C/bmAttributes" &&
    echo 500 > "$C/MaxPower"
}
configure || fatal descriptors
mkdir -p "$A" || fatal acm
[ "$(cat "$A/port_num")" = 0 ] || fatal port_num
if [ "$(cat "$A/console")" != 1 ]; then
    echo 1 > "$A/console" || fatal console
    [ "$(cat "$A/console")" = 1 ] || fatal console_readback
fi
# configfs resolves the target from the caller's cwd, not the link directory.
ln -s "$A" "$C/f1" || fatal link_acm
bind_usb() {
    echo "$1" > "$C/strings/0x409/configuration" &&
    echo "$UDC" > "$G/UDC" && [ "$(cat "$G/UDC")" = "$UDC" ]
}
acm_only() {
    endpoints=none
    for ep in ep0 ep1 ep2; do
        [ ! -e "$FFS/$ep" ] || endpoints="$ep"
    done
    binary=missing
    [ ! -x /apex/com.android.adbd/bin/adbd ] || binary=present
    log_usb "binary=$binary last_ep=$endpoints console=$(getprop init.svc.console)"
    log_usb "fallback=$1 adbd=$(getprop init.svc.adbd) ready=$(getprop sys.usb.ffs.ready)"
    if [ -n "$(cat "$G/UDC")" ]; then
        echo '' > "$G/UDC" || fatal fallback_unbind
    fi
    rm -f "$C/f2" || fatal unlink_adb
    bind_usb acm || fatal bind_acm
    setprop sys.usb.state acm
    log_usb "bound=acm udc=$UDC"
    exit 0
}
mkdir -p "$G/functions/ffs.adb" "$FFS" || acm_only ffs_dir
grep -q ' /dev/usb-ffs/adb functionfs ' /proc/mounts ||
    mount -t functionfs -o uid=2000,gid=2000,rmode=0770,fmode=0660 adb "$FFS" || acm_only mount
[ -e "$FFS/ep0" ] || acm_only ep0
setprop sys.usb.configfs 1 || acm_only configfs_prop
if [ "$(getprop init.svc.adbd)" = "running" ]; then
    setprop ctl.stop adbd || acm_only stop_adbd
    j=0
    while [ "$(getprop init.svc.adbd)" != "stopped" ]; do
        [ "$j" -lt 10 ] || acm_only stop_timeout
        j=$((j + 1))
        sleep 1
    done
fi
setprop sys.usb.ffs.ready 0
# Start only after ep0 exists. init.usb.configfs.rc also starts adbd on adb.
setprop sys.usb.config adb || acm_only config_prop
setprop ctl.start adbd || acm_only start
i=0
while [ "$(getprop sys.usb.ffs.ready)" != 1 ]; do
    [ "$i" -lt 20 ] || acm_only timeout
    i=$((i + 1))
    sleep 1
done
ln -s "$G/functions/ffs.adb" "$C/f2" || acm_only link_adb
bind_usb adb_acm || acm_only bind_adb
setprop sys.usb.state adb
log_usb "bound=adb_acm udc=$UDC ready=1"
