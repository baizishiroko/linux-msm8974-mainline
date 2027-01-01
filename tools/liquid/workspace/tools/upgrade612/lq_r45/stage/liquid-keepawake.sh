#!/system/bin/sh
# LIQUID keep-awake: runs in foreground as oneshot; kernel wakelock lq_boot_keep
# (held in liquid-msm8974.rc early-init and never released) blocks s2idle.
if [ -w /sys/power/wake_lock ]; then
    echo "lq_boot_keep" > /sys/power/wake_lock
fi
if [ -w /sys/module/kernel/parameters/consoleblank ]; then
    echo 0 > /sys/module/kernel/parameters/consoleblank
fi

i=0
while [ "$(getprop sys.boot_completed)" != "1" ] && [ "$i" -lt 120 ]; do
    i=$((i + 1))
    sleep 1
done

settings put system screen_off_timeout 1800000 >/dev/null 2>&1
settings put global stay_on_while_plugged_in 3 >/dev/null 2>&1
settings put system lockscreen.disabled 1 >/dev/null 2>&1
svc power stayon true >/dev/null 2>&1
locksettings set-disabled true >/dev/null 2>&1
input keyevent KEYCODE_WAKEUP >/dev/null 2>&1
sleep 5
locksettings set-disabled true >/dev/null 2>&1
echo "LQ_KEEPAWAKE done boot_completed=$(getprop sys.boot_completed) timeout=$(settings get system screen_off_timeout 2>/dev/null)" > /dev/kmsg
exit 0
