#!/system/bin/sh
# Root shell on ttyGS0 for serial-debug trial boots.
export PATH=/system/bin:/system/xbin
export HOME=/root
exec /system/bin/toybox setsid /system/bin/sh -i </dev/ttyGS0 >/dev/ttyGS0 2>&1
