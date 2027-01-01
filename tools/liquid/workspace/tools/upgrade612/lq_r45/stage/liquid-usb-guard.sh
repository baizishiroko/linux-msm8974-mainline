#!/system/bin/sh
# Foreground daemon managed by init (not oneshot cgroup): recover pure ADB bind if
# adbd restarts or USB state manager resets UDC. Never runs on serial trial boots.
log_usb() { echo "LQ_USB_GUARD $*" > /dev/kmsg; }

if grep -qw androidboot.liquid_serial=1 /proc/cmdline; then
    exit 0
fi

sleep 5
log_usb "started"
while true; do
    sleep 2
    if grep -qw androidboot.liquid_serial=1 /proc/cmdline; then
        exit 0
    fi
    G=/config/usb_gadget/g1
    [ -d "$G" ] || continue
    CFG=$(getprop sys.usb.config)
    FFSR=$(getprop sys.usb.ffs.ready)
    UDC=$(ls /sys/class/udc 2>/dev/null | head -n 1)
    [ -n "$UDC" ] || continue
    CUR=$(cat "$G/UDC" 2>/dev/null)

    if [ "$CFG" != "adb" ]; then
        # Restore adb config if USB manager set none (persist.sys.usb.config=adb).
        if [ "$CFG" = "none" ] && [ "$(getprop persist.sys.usb.config)" = "adb" ]; then
            log_usb "restore_config_none_to_adb"
            setprop sys.usb.config adb
        fi
        continue
    fi

    if [ -n "$CUR" ] && [ "$FFSR" != "1" ]; then
        # Bound with stale FFS descriptors (e.g. after adbd died): unbind so clean rebind happens.
        log_usb "unbind_stale cur=$CUR ffs_ready=$FFSR"
        echo "" > "$G/UDC"
        continue
    fi

    if [ -z "$CUR" ] && [ "$FFSR" = "1" ]; then
        # Ensure f1 link exists before binding.
        [ -e "$G/configs/b.1/f1" ] || ln -s "$G/functions/ffs.adb" "$G/configs/b.1/f1" 2>/dev/null
        echo "$UDC" > "$G/UDC" 2>/dev/null
        log_usb "rebind udc=$UDC cur=$(cat "$G/UDC" 2>/dev/null) ffs_ready=$FFSR"
    fi
done
